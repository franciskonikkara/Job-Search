"""Step 4: find people at each company on the day's list.

For each company: a recruiter, a hiring manager (security lead / manager /
CISO) and one person on the security team, with a work email where one can be
verified. Sources, all optional (keys in .env), tried in order:

  HUNTER_API_KEY  Hunter.io domain search: names, titles and work emails it
                  has found published, with a confidence score.
  APOLLO_API_KEY  Apollo.io people search by company + title.
  BRAVE_API_KEY   Brave Search API "X-ray" queries such as
                  site:linkedin.com/in "Stripe" "recruiter": names, titles,
                  profile links from public search results. No email.

LinkedIn itself is never logged in to or scraped (it bans accounts for
automation). Without any key, each job still gets ready-made LinkedIn and
Google search links for you to open yourself. Emails are never guessed.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from urllib.parse import quote_plus, urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import env, load_profile
from .db import Company, Contact, log
from .sources import http

_RECHECK_DAYS = 30
_RECRUITER = re.compile(r"(?i)recruit|talent|sourc|people partner|university relations|campus")
_MANAGER = re.compile(r"(?i)(security|cyber|infosec|soc|grc|risk|detection|incident|trust).*"
                      r"(manager|director|head|lead|vp|chief)|(manager|director|head|lead|vp)"
                      r".*(security|cyber|infosec|soc|grc|detection|incident)|\bciso\b|"
                      r"chief (information )?security")
_TEAM = re.compile(r"(?i)security|cyber|soc analyst|grc|detection|incident response|appsec|"
                   r"threat|vulnerab")


def role_of(title: str | None) -> str | None:
    t = title or ""
    if _RECRUITER.search(t):
        return "recruiter"
    if _MANAGER.search(t):
        return "hiring_manager"
    if _TEAM.search(t):
        return "team"
    return None


def short_name(company: str) -> str:
    n = re.sub(r"(?i)\b(inc|llc|corp(oration)?|co|ltd|pbc|l\.?p\.?|holdings|group)\b\.?", "",
               company or "")
    return re.sub(r"\s+", " ", re.sub(r"[,.]+$", "", n)).strip(" ,") or company


def search_links(company: str, job_title: str = "") -> list[dict]:
    """Links for finding people yourself (always available)."""
    co = short_name(company)
    li = "https://www.linkedin.com/search/results/people/?keywords="
    g = "https://www.google.com/search?q="
    return [
        {"label": "Recruiters on LinkedIn", "url": li + quote_plus(f"{co} recruiter")},
        {"label": "Security team on LinkedIn", "url": li + quote_plus(f"{co} security")},
        {"label": "Hiring manager (Google)",
         "url": g + quote_plus(f'site:linkedin.com/in "{co}" security (manager OR director OR head)')},
        {"label": "Recruiter (Google)",
         "url": g + quote_plus(f'site:linkedin.com/in "{co}" (recruiter OR "talent acquisition")')},
    ]


def _domain(c: Company) -> str | None:
    if c.website:
        host = urlparse(c.website if "//" in c.website else "https://" + c.website).hostname
        return host.removeprefix("www.") if host else None
    return None


# --- Providers --------------------------------------------------------------------

def _hunter(c: Company, key: str) -> list[dict]:
    params = {"api_key": key, "limit": 20, "type": "personal"}
    d = _domain(c)
    params["domain" if d else "company"] = d or short_name(c.name)
    r = http.get("https://api.hunter.io/v2/domain-search", key="hunter", params=params, timeout=30)
    if r.status_code != 200:
        raise RuntimeError(f"Hunter HTTP {r.status_code}: {r.text[:150]}")
    data = r.json().get("data") or {}
    if data.get("domain") and not c.website:
        c.website = "https://" + data["domain"]
    out = []
    for e in data.get("emails") or []:
        name = " ".join(x for x in (e.get("first_name"), e.get("last_name")) if x)
        if name and e.get("value"):
            out.append({"name": name, "title": e.get("position"), "email": e["value"],
                        "confidence": e.get("confidence"), "linkedin_url": e.get("linkedin"),
                        "source": "hunter"})
    return out


def _apollo(c: Company, key: str) -> list[dict]:
    r = http.get("https://api.apollo.io/api/v1/mixed_people/search", key="apollo", method="POST",
                 headers={"X-Api-Key": key, "Content-Type": "application/json"}, timeout=30,
                 json={"q_organization_name": short_name(c.name), "per_page": 25,
                       "person_titles": ["recruiter", "talent acquisition", "security manager",
                                         "director of security", "ciso", "security engineer",
                                         "security analyst"]})
    if r.status_code != 200:
        raise RuntimeError(f"Apollo HTTP {r.status_code}: {r.text[:150]}")
    out = []
    for p in r.json().get("people") or []:
        if p.get("name"):
            out.append({"name": p["name"], "title": p.get("title"),
                        "email": p.get("email") if p.get("email_status") == "verified" else None,
                        "confidence": 90 if p.get("email_status") == "verified" else None,
                        "linkedin_url": p.get("linkedin_url"), "source": "apollo"})
    return out


_LI_TITLE = re.compile(r"^(?P<name>[^|\-–—]+?)\s*[-–—|]\s*(?P<title>[^|]+?)(?:\s*[-–—|]\s*.*)?"
                       r"(?:\|\s*LinkedIn)?$")


def _brave(c: Company, key: str) -> list[dict]:
    co = short_name(c.name)
    out = []
    for q in (f'site:linkedin.com/in "{co}" (recruiter OR "talent acquisition")',
              f'site:linkedin.com/in "{co}" security (manager OR director OR head OR lead)',
              f'site:linkedin.com/in "{co}" ("security engineer" OR "security analyst")'):
        r = http.get("https://api.search.brave.com/res/v1/web/search", key="brave", timeout=30,
                     headers={"X-Subscription-Token": key, "Accept": "application/json"},
                     params={"q": q, "count": 10})
        if r.status_code != 200:
            raise RuntimeError(f"Brave HTTP {r.status_code}: {r.text[:150]}")
        for res in (r.json().get("web") or {}).get("results") or []:
            url = res.get("url") or ""
            if "linkedin.com/in/" not in url:
                continue
            m = _LI_TITLE.match(re.sub(r"\s*\|\s*LinkedIn\s*$", "", res.get("title") or ""))
            if not m:
                continue
            title = m["title"].strip()
            # The company should appear in the title or snippet, else it's someone else.
            blob = (title + " " + (res.get("description") or "")).lower()
            if co.lower().split()[0] not in blob:
                continue
            out.append({"name": m["name"].strip(), "title": title, "email": None,
                        "confidence": None, "linkedin_url": url.split("?")[0], "source": "search"})
    return out


def providers() -> list[tuple[str, object, str]]:
    out = []
    for name, fn, var in (("Hunter", _hunter, "HUNTER_API_KEY"), ("Apollo", _apollo, "APOLLO_API_KEY"),
                          ("Brave search", _brave, "BRAVE_API_KEY")):
        if env(var):
            out.append((name, fn, env(var)))
    return out


def find_for(db: Session, c: Company, *, refresh: bool = False) -> list[Contact]:
    """Contacts for a company (cached for 30 days)."""
    have = db.execute(select(Contact).where(Contact.company_id == c.id)).scalars().all()
    fresh = c.contacts_checked and c.contacts_checked > date.today() - timedelta(days=_RECHECK_DAYS)
    if (fresh and not refresh) or not providers():
        return have
    want = int(load_profile().get("contacts_per_company") or 3)
    found: list[dict] = []
    errors = []
    for name, fn, key in providers():
        try:
            found += fn(c, key)
        except Exception as exc:  # noqa: BLE001 - try the next provider
            errors.append(f"{name}: {exc}"[:200])
        roles = {role_of(f["title"]) for f in found}
        if {"recruiter", "hiring_manager", "team"} <= roles and any(f["email"] for f in found):
            break
    # One per role first (recruiter, hiring manager, team), emails preferred.
    found.sort(key=lambda f: (f["email"] is None, -(f["confidence"] or 0)))
    known = {(x.name.lower()) for x in have}
    picked: dict[str, dict] = {}
    for f in found:
        role = role_of(f["title"])
        if role and role not in picked and f["name"].lower() not in known:
            picked[role] = f
    extra = [f for f in found if role_of(f["title"]) and f not in picked.values()
             and f["name"].lower() not in known]
    chosen = list(picked.values()) + extra
    for f in chosen[:max(0, want - len(have))]:
        db.add(Contact(company_id=c.id, name=f["name"][:255], title=(f["title"] or "")[:255],
                       role=role_of(f["title"]) or "team", email=f["email"],
                       email_confidence=f["confidence"], linkedin_url=f["linkedin_url"],
                       source=f["source"]))
    c.contacts_checked = date.today()
    log(db, "contacts_searched", f"{c.name}: {len(chosen)} found",
        errors=errors or None)
    db.commit()
    return db.execute(select(Contact).where(Contact.company_id == c.id)).scalars().all()
