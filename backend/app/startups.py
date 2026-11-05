"""Startup sources: YC companies that are hiring, plus link-outs to job sites.

YC: the open-source yc-oss project republishes YC's public company directory
as JSON daily (https://github.com/yc-oss/api). Hiring companies with US or
remote roles are stored as Companies (startup_source "YC W24", website set),
and the daily gather checks their Greenhouse / Lever / Ashby boards like any
network company, so their open roles flow into the curated list.

Wellfound forbids scraping in its terms and hiring.cafe has no public API, so
those (and YC's Work at a Startup, which needs a login) are offered as search
links you open yourself.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote, quote_plus, urlparse

import requests
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import crud, models

YC_HIRING_URL = "https://yc-oss.github.io/api/companies/hiring.json"
_US_REGIONS = {"United States of America", "America / Canada", "Remote",
               "Partly Remote", "Fully Remote"}
_SEASON = {"winter": "W", "summer": "S", "spring": "X", "fall": "F"}


@dataclass
class StartupImportResult:
    fetched: int = 0
    us_hiring: int = 0
    stored: int = 0


def _batch_tag(batch: str | None) -> str:
    m = re.match(r"(\w+)\s+(\d{4})", batch or "")
    if not m:
        return "YC"
    return f"YC {_SEASON.get(m.group(1).lower(), m.group(1)[0])}{m.group(2)[2:]}"


def _is_name_collision(company: models.Company, yc: dict) -> bool:
    """True if `company` (matched by normalized name) is clearly another employer.

    Telltale: far more H-1B approvals than the startup has employees.
    """
    approvals = (company.uscis_initial_approvals or 0) + (
        company.uscis_continuing_approvals or 0)
    team = int(yc.get("team_size") or 0)
    return approvals > max(10 * team, 50)


def import_yc(db: Session) -> StartupImportResult:
    result = StartupImportResult()
    data = requests.get(YC_HIRING_URL, timeout=60).json()
    result.fetched = len(data)
    # Rebuilt from scratch each time, so startups that stop hiring drop off.
    db.query(models.Company).filter(models.Company.startup_source.is_not(None)) \
        .update({models.Company.startup_source: None})
    for c in data:
        if c.get("status") not in (None, "Active") or not c.get("isHiring"):
            continue
        if not _US_REGIONS & set(c.get("regions") or []):
            continue
        result.us_hiring += 1
        company = crud.get_or_create_company(db, c.get("name"))
        if company is None:
            continue
        if _is_name_collision(company, c):
            # e.g. YC "Lucid" vs Lucid Motors' "Lucid Group Usa Inc": keep the
            # startup separate so it doesn't inherit someone else's H-1B record.
            company = crud.get_or_create_company(
                db, f"{c['name']} ({_batch_tag(c.get('batch'))})")
        company.startup_source = _batch_tag(c.get("batch"))
        if c.get("website") and not company.website:
            company.website = c["website"][:512]
        result.stored += 1
    db.commit()
    return result


def website_slug(url: str | None) -> str | None:
    """'https://www.circuithub.com/' -> 'circuithub' (a likely ATS slug)."""
    if not url:
        return None
    host = urlparse(url if "//" in url else "//" + url).hostname or ""
    parts = [p for p in host.lower().split(".") if p not in ("www", "")]
    return parts[0] if len(parts) >= 2 and len(parts[0]) >= 3 else None


def startup_boards(db: Session) -> list[models.Company]:
    return db.execute(
        select(models.Company).where(models.Company.startup_source.is_not(None))
    ).scalars().all()


def startup_search_links(role: str) -> list[dict[str, str]]:
    """Searches on startup job sites (opened by you, never scraped)."""
    hc_state = '{"searchQuery":"%s"}' % role.replace('"', "")
    return [
        {"label": f"hiring.cafe: {role} (turn on the visa-sponsorship filter)",
         "url": "https://hiringcafe.com/classic?searchState=" + quote(hc_state)},
        {"label": f"Wellfound: {role} (use the visa sponsorship filter)",
         "url": "https://wellfound.com/role/" + quote(role.lower().replace(" ", "-"))},
        {"label": "YC Work at a Startup (sign in, then filter: US visa sponsorship)",
         "url": "https://www.workatastartup.com/jobs"},
        {"label": f"Google: {role} at YC startups that sponsor visas",
         "url": "https://www.google.com/search?q=" + quote_plus(
             f'site:ycombinator.com/companies "{role}" "visa"')},
    ]
