"""Jobright's daily new-grad / internship lists, published as GitHub READMEs.

jobright.ai has no public API; these lists are meant to be read. Each row:
  | **[Company](url)** | Title | Level | Location | tier | [apply](url) | Date |
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime

from . import http

SOURCES = [f"https://raw.githubusercontent.com/jobright-ai/{repo}/master/README.md" for repo in (
    "2026-Engineering-New-Grad", "2026-Software-Engineer-New-Grad", "2026-Consultant-New-Grad",
    "2026-Legal-New-Grad", "2026-Engineer-Internship", "2026-Software-Engineer-Internship",
    "2026-Consultant-Internship", "Daily-H1B-Jobs-In-Tech")]

_LINK_RE = re.compile(r"\[([^\]]*)\]\(([^)]*)\)")
_BOLD_LINK_RE = re.compile(r"\*\*\[([^\]]+)\]\(([^)]*)\)\*\*")
_TIER_GOLD = "🏅"
_TIER_SILVER = "🥈"


@dataclass
class JobrightJob:
    company: str
    company_url: str | None
    title: str
    level: str | None
    location: str | None
    h1b_tier: str  # "explicit" | "history" | "unknown"
    apply_url: str | None
    date_posted: date | None
    category: str | None = None


@dataclass
class FetchResult:
    jobs: list[JobrightJob] = field(default_factory=list)
    source_url: str = ""
    error: str | None = None


def _parse_date(text: str) -> date | None:
    text = (text or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%b %d, %Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    # New-grad feed uses "Sep 18" (no year). Assume the current year, but if
    # that lands in the future (e.g. parsing in January), roll back a year.
    for fmt in ("%b %d", "%B %d"):
        try:
            d = datetime.strptime(text, fmt).date()
            today = date.today()
            d = d.replace(year=today.year)
            if (d - today).days > 30:
                d = d.replace(year=today.year - 1)
            return d
        except ValueError:
            continue
    return None


# Work-model values that appear as their own column in the new-grad feed.
_WORK_MODELS = {"remote", "on site", "onsite", "hybrid", "in person"}


def _split_row(line: str) -> list[str]:
    """Split a markdown table row into trimmed cells."""
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [c.strip() for c in line.split("|")]


def _is_separator(cells: list[str]) -> bool:
    return all(set(c) <= {"-", ":", " "} and c for c in cells if c != "")


def parse_markdown(md: str) -> list[JobrightJob]:
    jobs: list[JobrightJob] = []
    current_category: str | None = None
    last_company: str | None = None
    last_company_url: str | None = None

    for raw in md.splitlines():
        line = raw.strip()

        # Track the <summary>Category</summary> section headings.
        m = re.search(r"<summary>(.*?)</summary>", line, re.IGNORECASE)
        if m:
            current_category = re.sub(r"<[^>]+>", "", m.group(1)).strip()
            continue

        if not line.startswith("|"):
            continue
        cells = _split_row(line)
        if len(cells) < 5:
            continue
        # Skip header + separator rows.
        joined = " ".join(cells).lower()
        if "job title" in joined and "company" in joined:
            continue
        if _is_separator(cells):
            continue

        company_cell = cells[0]

        # Company: bold-link, plain link, '↳' continuation, or empty.
        if company_cell in ("↳", "⤷", "") or company_cell.startswith("↳"):
            company = last_company
            company_url = last_company_url
            title_idx = 1
        else:
            bm = _BOLD_LINK_RE.search(company_cell)
            lm = _LINK_RE.search(company_cell)
            if bm:
                company, company_url = bm.group(1).strip(), bm.group(2).strip()
            elif lm:
                company, company_url = lm.group(1).strip(), lm.group(2).strip()
            else:
                company = re.sub(r"[*\[\]]", "", company_cell).strip() or None
                company_url = None
            last_company, last_company_url = company, company_url
            title_idx = 1

        if not company:
            continue

        title_cell = cells[title_idx] if len(cells) > title_idx else ""
        # In the new-grad/internship layout the TITLE is a bold-link that also
        # carries the apply URL. Extract both the text and the URL here.
        apply_url = None
        tm = _BOLD_LINK_RE.search(title_cell) or _LINK_RE.search(title_cell)
        if tm:
            title = tm.group(1).strip()
            url_in_title = tm.group(2).strip()
            if "jobright" in url_in_title or "/jobs/" in url_in_title:
                apply_url = url_in_title
        else:
            title = re.sub(r"\*+", "", title_cell).strip()
        if not title:
            continue

        # Locate remaining special cells by content rather than fixed index,
        # since the two feed layouts differ in column count/order.
        tier = "unknown"
        date_posted = None
        level = None
        work_model = None
        location_parts: list[str] = []

        for c in cells[title_idx + 1 :]:
            if _TIER_GOLD in c:
                tier = "explicit"
                continue
            if _TIER_SILVER in c:
                tier = "history"
                continue
            am = _LINK_RE.search(c)
            if am and ("apply" in c.lower() or "jobright" in am.group(2)):
                apply_url = am.group(2).strip()
                continue
            d = _parse_date(c)
            if d is not None:
                date_posted = d
                continue
            if c.strip().lower() in _WORK_MODELS:
                work_model = c.strip()
                continue
            # Heuristic: level cells contain seniority words.
            if re.search(
                r"intern|junior|mid|senior|staff|principal|lead|director|"
                r"vp|c-level|entry|associate|manager",
                c, re.IGNORECASE,
            ) and len(c) < 60 and level is None:
                level = c
                continue
            if c:
                location_parts.append(c)

        location = ", ".join(p for p in location_parts if p) or None
        # Fold the work model into the location display when present.
        if work_model:
            location = f"{location} ({work_model})" if location else work_model

        jobs.append(JobrightJob(
            company=company, company_url=company_url, title=title,
            level=level, location=location, h1b_tier=tier,
            apply_url=apply_url, date_posted=date_posted,
            category=current_category,
        ))

    return jobs




def fetch_all() -> tuple[list[JobrightJob], list[str]]:
    jobs, errors = [], []
    for url in SOURCES:
        try:
            r = http.get(url, timeout=30)
            r.raise_for_status()
            jobs += parse_markdown(r.text)
        except Exception as exc:  # noqa: BLE001 - one list failing shouldn't stop the rest
            errors.append(f"jobright {url.split('/')[4]}: {exc}"[:200])
    return jobs, errors
