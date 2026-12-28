"""Which job board does a company use? Probed once, cached in the boards table.

Greenhouse / Lever / Ashby boards are tried under slugs built from the whole
core name ("palo alto networks" -> paloaltonetworks, palo-alto-networks); a
first-word slug ("general" for General Motors) usually belongs to someone
else, so it's only tried for one-word names. Greenhouse also reports the
board's company name, which must match. Workday / SmartRecruiters boards
can't be guessed and are learned from job links instead (ats.board_from_url).
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import names
from ..db import Board
from . import http

_RECHECK_MISS_DAYS = 60


def candidate_slugs(name: str) -> list[str]:
    toks = [t for t in names.core_tokens(name) if t.isalnum()]
    if not toks or len(toks) > 4:
        return []
    cands = ["".join(toks)] + (["-".join(toks)] if len(toks) > 1 else [])
    return [c for c in dict.fromkeys(cands) if len(c) >= 3]


def _probe(platform: str, slug: str, name: str) -> bool:
    try:
        if platform == "greenhouse":
            r = http.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}", key=f"gh:{slug}",
                         timeout=15)
            if r.status_code != 200:
                return False
            board = r.json().get("name") or ""
            if names.key(board) != names.key(name) and not (
                    set(names.core_tokens(board)) & set(names.core_tokens(name))):
                return False
            j = http.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs",
                         key=f"gh:{slug}", timeout=15)
            return j.status_code == 200 and bool(j.json().get("jobs"))
        if platform == "lever":
            r = http.get(f"https://api.lever.co/v0/postings/{slug}?mode=json&limit=1",
                         key=f"lever:{slug}", timeout=15)
            return r.status_code == 200 and isinstance(r.json(), list) and bool(r.json())
        if platform == "ashby":
            r = http.get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}",
                         key=f"ashby:{slug}", timeout=15)
            return r.status_code == 200 and bool(r.json().get("jobs"))
    except (http.CoolingDown, ValueError, OSError):
        return False
    except Exception:  # noqa: BLE001 - network errors mean "not found this time"
        return False
    return False


def _find(name: str) -> tuple[str, str] | None:
    for slug in candidate_slugs(name):
        for platform in ("greenhouse", "ashby", "lever"):
            if _probe(platform, slug, name):
                return platform, slug
    return None


def resolve(db: Session, company_names: list[str], limit: int = 150) -> int:
    """Probe up to `limit` companies not checked recently. Returns boards found."""
    have = {names.key(b.company): b for b in db.execute(select(Board)).scalars()}
    stale = date.today() - timedelta(days=_RECHECK_MISS_DAYS)
    todo = []
    for n in dict.fromkeys(company_names):
        b = have.get(names.key(n))
        if b is None or (b.platform is None and b.checked < stale):
            todo.append(n)
        if len(todo) >= limit:
            break
    found = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        for n, hit in zip(todo, pool.map(_find, todo)):
            b = have.get(names.key(n)) or Board(company=n)
            b.platform, b.slug = hit if hit else (None, None)
            b.checked = date.today()
            db.add(b)
            found += hit is not None
    db.commit()
    return found


def learn(db: Session, company: str, platform: str, slug: str) -> None:
    """Remember a board seen in a job link."""
    exists = db.execute(select(Board).where(Board.platform == platform,
                                            Board.slug == slug)).first()
    if not exists:
        db.add(Board(company=company, platform=platform, slug=slug, checked=date.today()))


def known(db: Session) -> list[tuple[str, str, str]]:
    return [(b.company, b.platform, b.slug) for b in db.execute(
        select(Board).where(Board.platform.is_not(None))).scalars()]
