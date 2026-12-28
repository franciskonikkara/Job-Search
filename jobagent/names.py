"""Company names: matching across sources, and the company record with its
visa signals.

The same employer appears as "Amazon Com Services Llc" (USCIS), "Amazon"
(job board) and "Amazon Web Services (AWS)" (LinkedIn). Names are reduced to
a core (legal suffixes and generic words removed) and matched on the whole
core first, then its first two words, then its first word when that word is
distinctive enough to stand alone.
"""
from __future__ import annotations

import re
import time
from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .db import Company, EVerify, Sponsor

_SUFFIXES = re.compile(r"\b(inc|llc|l l c|corp|corporation|co|company|ltd|limited|"
                       r"plc|group|holdings|usa|pbc|lp|llp)\b")
_GENERIC = {
    "the", "com", "services", "service", "solutions", "technologies", "technology",
    "tech", "systems", "software", "labs", "lab", "global", "international", "intl",
    "america", "americas", "north", "us", "usa", "incorporated", "enterprises",
    "enterprise", "consulting", "and", "of", "pllc", "pc", "na", "n", "a", "s", "de",
    "ai", "hq", "io",
}
_NOT_DISTINCTIVE = {
    "american", "national", "united", "first", "general", "new", "south", "east",
    "west", "digital", "advanced", "capital", "data", "cyber", "security", "smart",
    "blue", "red", "green", "bank", "health", "medical", "university", "state",
    "city", "county", "great", "pacific", "atlantic", "applied", "integrated",
    "innovative", "info", "information", "net", "cloud", "best", "prime", "premier",
    "star", "sun", "world", "my", "one", "open", "next", "true", "royal", "center",
    "community", "children", "public", "big", "little", "all", "pro", "max",
    "super", "total", "scale", "insight", "notable", "ripple", "anchor",
}


def normalize(name: str) -> str:
    v = re.sub(r"\([^)]*\)", " ", (name or "").lower())
    v = re.sub(r"[^a-z0-9 ]", " ", v)
    v = _SUFFIXES.sub(" ", v)
    return re.sub(r"\s+", " ", v).strip()


def core_tokens(name: str) -> list[str]:
    return [t for t in normalize(name).split() if t not in _GENERIC]


def match_keys(name: str) -> list[str]:
    toks = core_tokens(name)
    if not toks:
        n = normalize(name)
        return [n] if n else []
    keys = [" ".join(toks)]
    if len(toks) > 2:
        keys.append(" ".join(toks[:2]))
    if len(toks) > 1 and len(toks[0]) >= 4 and toks[0] not in _NOT_DISTINCTIVE:
        keys.append(toks[0])
    return list(dict.fromkeys(keys))


def key(name: str) -> str:
    ks = match_keys(name)
    return ks[0] if ks else normalize(name) or (name or "").lower()


class NameIndex:
    """name -> items, looked up by the most specific key that has any."""

    def __init__(self) -> None:
        self.by_key: dict[str, list] = defaultdict(list)

    def add(self, name: str, item) -> None:
        for k in match_keys(name):
            self.by_key[k].append(item)

    def lookup(self, name: str) -> list:
        for k in match_keys(name):
            if self.by_key.get(k):
                return self.by_key[k]
        return []


# --- Visa signals -------------------------------------------------------------------

_SPONSORS: tuple[float, NameIndex] | None = None


def sponsor_index(db: Session) -> NameIndex:
    """All H-1B sponsors (~160k) by name, cached for 30 minutes."""
    global _SPONSORS
    if _SPONSORS and time.monotonic() - _SPONSORS[0] < 1800:
        return _SPONSORS[1]
    idx = NameIndex()
    for sid, name, score, appr in db.execute(
            select(Sponsor.id, Sponsor.name, Sponsor.score, Sponsor.approvals)):
        idx.add(name, (sid, score or 0, appr or 0))
    _SPONSORS = (time.monotonic(), idx)
    return idx


def best_sponsor(db: Session, name: str) -> tuple[int, int, int] | None:
    hits = sponsor_index(db).lookup(name)
    return max(hits, key=lambda h: (h[1], h[2])) if hits else None


def _workforce_rank(size: str | None) -> int:
    m = re.match(r"[\d,]+", size or "")
    return int(m.group(0).replace(",", "")) if m else 0


def everify_lookup(db: Session, name: str) -> EVerify | None:
    """Best E-Verify match (Open preferred). The bare first-word key is never
    used: with 1.27M employers it finds a wrong one far too often."""
    keys = match_keys(name)
    want = normalize(name)
    for k in [k for k in keys if k == keys[0] or " " in k]:
        conds = [EVerify.core == k, EVerify.dba_core == k]
        if " " in k:
            conds.append(EVerify.core.between(k + " ", k + " ~"))
        hits = db.execute(select(EVerify).where(or_(*conds)).limit(50)).scalars().all()
        if hits:
            return max(hits, key=lambda e: (e.status == "Open", normalize(e.name) == want,
                                            _workforce_rank(e.workforce), e.core == k))
    return None


def company(db: Session, name: str, *, website: str | None = None,
            startup: str | None = None) -> Company:
    """The company record for a name, created (with visa signals) if new."""
    name = (name or "").strip() or "Unknown"
    k = key(name)
    c = db.execute(select(Company).where(Company.key == k)).scalar_one_or_none()
    if c is None and not (startup or "").startswith("YC"):
        # "Openai Opco Llc" -> the existing "OpenAI" (its shorter key). Not for
        # YC companies, whose short names collide ("Lucid" vs Lucid Motors).
        for k2 in match_keys(name)[1:]:
            c = db.execute(select(Company).where(Company.key == k2)).scalar_one_or_none()
            if c is not None and not (c.startup or "").startswith("YC"):
                break
            c = None
    if c is None:
        c = Company(name=name, key=k)
        db.add(c)
    if website and not c.website:
        c.website = website
    if startup and not c.startup:
        c.startup = startup
    if c.checked is None or c.checked < date.today() - timedelta(days=30):
        refresh_signals(db, c)
    db.flush()
    return c


def refresh_signals(db: Session, c: Company) -> None:
    s = best_sponsor(db, c.name)
    # A small startup's name colliding with a big sponsor ("Lucid" (YC) vs
    # Lucid Motors) would credit it with someone else's H-1B history, so YC
    # companies need the full core name to match. Unicorns are big enough that
    # "OpenAI" -> "OpenAI OpCo LLC" is the real thing.
    if s and (c.startup or "").startswith("YC") and key(db.get(Sponsor, s[0]).name) != c.key:
        s = None
    c.sponsor_id, c.h1b_score, c.h1b_approvals = (s if s else (None, 0, 0))
    e = everify_lookup(db, c.name)
    c.everify = e.status if e else None
    c.everify_workforce = e.workforce if e else None
    c.checked = date.today()


def merge_duplicates(db: Session) -> int:
    """Fold companies stored under a longer name ("Openai Opco Llc") into the
    one with their shorter key ("OpenAI"). YC companies are left alone."""
    from .db import Contact, Job
    by_key = {c.key: c for c in db.execute(select(Company)).scalars()}
    merged = 0
    for c in list(by_key.values()):
        if (c.startup or "").startswith("YC"):
            continue
        for k2 in match_keys(c.name)[1:]:
            target = by_key.get(k2)
            if target is None or target.id == c.id or (target.startup or "").startswith("YC"):
                continue
            for model in (Job, Contact):
                db.query(model).filter(model.company_id == c.id).update(
                    {model.company_id: target.id})
            if c.startup and not target.startup:
                target.startup = c.startup
            target.website = target.website or c.website
            db.delete(c)
            by_key.pop(c.key, None)
            merged += 1
            break
    db.commit()
    return merged
