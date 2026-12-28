"""Listing feeds and startup lists.

Job feeds (each link goes to the employer's own posting):
  * SimplifyJobs new-grad / internship lists on GitHub. Maintained by people,
    with a sponsorship flag; "citizenship required" / "no sponsorship" rows
    are dropped.
  * VC portfolio boards hosted on Getro (Accel, General Catalyst, ...): the
    public search page already contains the first 20 results per search.
Startup lists (which companies count as startups / unicorns):
  * YC companies that are hiring (yc-oss, an open mirror of YC's directory).
  * Wikipedia's list of unicorn startups (private, valued at $1B+).
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from urllib.parse import quote

from . import http


@dataclass
class Listing:
    company: str
    title: str
    url: str
    location: str | None
    posted: date | None
    source: str
    startup: str | None = None   # "VC: Accel" for VC-board listings


# --- SimplifyJobs -------------------------------------------------------------------

_SIMPLIFY = ("https://raw.githubusercontent.com/SimplifyJobs/{repo}/dev/"
             ".github/scripts/listings.json")
SIMPLIFY_REPOS = ("New-Grad-Positions", "Summer2026-Internships")
_BLOCKED = {"U.S. Citizenship is Required", "Does Not Offer Sponsorship"}


def simplify(max_age_days: int = 45) -> tuple[list[Listing], list[str]]:
    out, errors = [], []
    cutoff = time.time() - max_age_days * 86400
    for repo in SIMPLIFY_REPOS:
        try:
            r = http.get(_SIMPLIFY.format(repo=repo), key=f"simplify:{repo}", timeout=90)
            r.raise_for_status()
            rows = r.json()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Simplify {repo}: {exc}"[:200])
            continue
        for x in rows:
            posted = x.get("date_posted") or 0
            if (not x.get("active") or not x.get("is_visible", True)
                    or x.get("sponsorship") in _BLOCKED or (posted and posted < cutoff)
                    or not (x.get("company_name") and x.get("title") and x.get("url"))):
                continue
            out.append(Listing(
                company=x["company_name"].strip(), title=x["title"].strip(), url=x["url"].strip(),
                location="; ".join(x.get("locations") or []) or None,
                posted=datetime.fromtimestamp(posted, tz=timezone.utc).date() if posted else None,
                source="simplify"))
    return out, errors


# --- VC portfolio boards (Getro) ----------------------------------------------------

# Checked 2026-11-13. Sequoia / Lightspeed / Kleiner use Consider, whose search
# needs a session token, so they aren't included.
GETRO_BOARDS = {
    "Accel": "jobs.accel.com", "General Catalyst": "jobs.generalcatalyst.com",
    "Insight Partners": "jobs.insightpartners.com", "Khosla Ventures": "jobs.khoslaventures.com",
    "8VC": "jobs.8vc.com", "Thrive Capital": "jobs.thrivecap.com",
    "Notable Capital": "jobs.notablecap.com", "Menlo Ventures": "jobs.menlovc.com",
    "Forgepoint Capital": "jobs.forgepointcap.com",
}
GETRO_TERMS = ("security analyst", "security engineer", "cybersecurity", "SOC analyst", "GRC",
               "incident response", "detection", "cloud security", "network security",
               "security consultant", "devops", "site reliability", "cloud engineer", "python engineer")
_NEXT = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


def vc_boards(pause: float = 1.0) -> tuple[list[Listing], list[str]]:
    out, errors, seen = [], [], set()
    for fund, host in GETRO_BOARDS.items():
        for term in GETRO_TERMS:
            try:
                r = http.get(f"https://{host}/jobs?q={quote(term)}", key=f"getro:{host}")
                r.raise_for_status()
                m = _NEXT.search(r.text)
                found = (json.loads(m.group(1))["props"]["pageProps"]["initialState"]
                         ["jobs"]["found"]) if m else []
            except http.CoolingDown:
                break
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{fund}: {exc}"[:200])
                break
            for j in found:
                link = (j.get("url") or "").strip()
                company = ((j.get("organization") or {}).get("name") or "").strip()
                if not link or not company or link in seen:
                    continue
                seen.add(link)
                created = j.get("createdAt")
                posted = None
                if isinstance(created, (int, float)):
                    posted = datetime.fromtimestamp(created, tz=timezone.utc).date()
                elif isinstance(created, str):
                    try:
                        posted = datetime.fromisoformat(created.replace("Z", "+00:00")).date()
                    except ValueError:
                        pass
                out.append(Listing(company=company, title=(j.get("title") or "").strip(),
                                   url=link, location="; ".join(j.get("locations") or []) or None,
                                   posted=posted, source="vc", startup=f"VC: {fund}"))
            time.sleep(pause)
    return out, errors


# --- Startup lists ----------------------------------------------------------------

_YC = "https://yc-oss.github.io/api/companies/hiring.json"
_US = {"United States of America", "America / Canada", "Remote", "Partly Remote"}
_SEASON = {"winter": "W", "summer": "S", "spring": "X", "fall": "F"}


def yc_companies() -> list[dict]:
    """[{name, website, tag}] for YC companies hiring in the US."""
    r = http.get(_YC, timeout=60)
    r.raise_for_status()
    out = []
    for c in r.json():
        if c.get("status") not in (None, "Active") or not (set(c.get("regions") or []) & _US):
            continue
        season, _, year = (c.get("batch") or "").partition(" ")
        tag = f"YC {_SEASON.get(season.lower(), season[:1])}{year[-2:]}" if year else "YC"
        out.append({"name": c["name"], "website": c.get("website"), "tag": tag})
    return out


_WIKI = ("https://en.wikipedia.org/w/api.php?action=parse&page=List_of_unicorn_startup_companies"
         "&prop=wikitext&format=json&formatversion=2")


def _wiki_text(cell: str) -> str:
    cell = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", cell, flags=re.S)
    cell = re.sub(r"\[\[([^|\]]*\|)?([^\]]*)\]\]", r"\2", cell)
    cell = re.sub(r"\{\{[^}]*\}\}", "", cell)
    return re.sub(r"'{2,}", "", cell).strip()


def unicorns() -> tuple[list[dict], list[str]]:
    """([{name, tag}] for current US unicorns, [names of former unicorns]).

    Former unicorns went public or were acquired (Snowflake, Coinbase...):
    they are regular employers now, never "startups"."""
    r = http.get(_WIKI, timeout=60)
    r.raise_for_status()
    wikitext = r.json()["parse"]["wikitext"]
    current, former = [], []
    for table in re.findall(r"\{\| class=\"wikitable[^\n]*\n(.*?)\n\|\}", wikitext, re.S):
        header = table.split("\n|-")[0].replace(" ", "")
        if "!Company" not in header:
            continue
        exited = "Exit" in header
        for row in table.split("\n|-")[1:]:
            cells = [c[1:].strip() for c in row.strip().split("\n") if c.startswith("|")]
            if not cells:
                continue
            name = _wiki_text(cells[0])
            if not name:
                continue
            if exited:
                former.append(name)
            elif len(cells) >= 5 and "United States" in row:
                val = re.search(r"[\d.]+", _wiki_text(cells[1]))
                current.append({"name": name, "tag": f"Unicorn (${val.group(0)}B)" if val else "Unicorn"})
    return current, former
