"""Step 1 of the day: find new cybersecurity postings. No AI involved.

  1. Startup lists (YC hiring, US unicorns, refreshed every 3 days) mark which
     companies count as startups for the 80/20 split.
  2. Feeds: SimplifyJobs, VC portfolio boards, Jobright lists.
  3. Company job boards (Greenhouse / Lever / Ashby / Workday /
     SmartRecruiters): every board already known, boards learned from feed
     links, and up to 150 newly probed companies a day (startups and top H-1B
     sponsors first).
Only cybersecurity titles are stored, and only from employers with a visa
path: H-1B history, E-Verify (STEM OPT), or a startup / unicorn.
"""
from __future__ import annotations

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import names
from .config import DATA
from .db import Company, Job, SessionLocal, Sponsor, log
from .roles import categorize, is_target
from .sources import boards as board_mod
from .sources import feeds, http, jobright
from .sources.ats import board_from_url, fetch_company

_STARTUPS = os.path.join(DATA, "startups.json")
_MIN_H1B = 30
_NEW_PROBES = 150


@dataclass
class Result:
    seen: int = 0
    cyber: int = 0
    added: int = 0
    filled: int = 0
    errors: list[str] = field(default_factory=list)
    by_source: dict[str, int] = field(default_factory=dict)


def _posted(raw) -> date | None:
    if raw in (None, ""):
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    s = str(raw)
    if s.isdigit():  # Lever: epoch ms
        return datetime.fromtimestamp(int(s) / 1000, tz=timezone.utc).date()
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
    except ValueError:
        return None


class Store:
    """Adds jobs with dedupe by link and by (company, title)."""

    def __init__(self, db: Session, result: Result):
        self.db, self.r = db, result
        self.by_url = {u: (i, bool(d)) for i, u, d in db.execute(
            select(Job.id, Job.url, Job.description.is_not(None)))}
        self.by_key = {(c, names.normalize(t)): i for i, c, t in db.execute(
            select(Job.id, Job.company_id, Job.title))}
        self.companies: dict[str, Company] = {}

    def company(self, name: str, startup: str | None = None) -> Company:
        k = names.key(name)
        if k in _EXITED:
            startup = None
        c = self.companies.get(k)
        if c is None or (startup and not c.startup):
            c = names.company(self.db, name, startup=startup)
            if (c.startup or "").startswith("VC:") and (c.everify_workforce or "").startswith(
                    ("5,000", "10,000")):
                c.startup = None  # a VC portfolio company this big isn't a startup
            self.companies[k] = c
        return c

    @staticmethod
    def visa_path(c: Company) -> bool:
        return c.h1b_score >= _MIN_H1B or c.everify == "Open" or bool(c.startup)

    def add(self, *, company: str, title: str, url: str | None, location: str | None,
            description: str | None, posted, source: str, startup: str | None = None) -> None:
        self.r.seen += 1
        if not title or not url or not is_target(title):
            return
        self.r.cyber += 1
        c = self.company(company, startup)
        if not self.visa_path(c):
            return
        k = (c.id, names.normalize(title))
        jid = self.by_url.get(url, (None, False))[0] or self.by_key.get(k)
        if jid is not None:
            job = self.db.get(Job, jid)
            if description and not job.description:
                job.description = description
                job.posted = job.posted or _posted(posted)
                self.r.filled += 1
            return
        job = Job(company_id=c.id, title=title.strip()[:255], url=url[:1024],
                  location=(location or None) and location[:255], description=description,
                  category=categorize(title), source=source, posted=_posted(posted))
        self.db.add(job)
        self.db.flush()
        self.by_url[url] = (job.id, bool(description))
        self.by_key[k] = job.id
        self.r.added += 1
        self.r.by_source[source] = self.r.by_source.get(source, 0) + 1
        b = board_from_url(url)
        if b:
            board_mod.learn(self.db, c.name, *b)


def refresh_startups(db: Session, force: bool = False) -> int:
    """Tag YC and unicorn companies. Cached for 3 days."""
    fresh = os.path.exists(_STARTUPS) and time.time() - os.path.getmtime(_STARTUPS) < 3 * 86400
    if fresh and not force:
        with open(_STARTUPS, encoding="utf-8") as fh:
            data = json.load(fh)
    else:
        current, former = feeds.unicorns()
        data = {"yc": feeds.yc_companies(), "unicorns": current, "former": former}
        with open(_STARTUPS, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
    exited = {names.key(n) for n in data.get("former", [])}
    tags = {names.key(u["name"]): (u["name"], u["tag"], None) for u in data["unicorns"]}
    for y in data["yc"]:
        tags.setdefault(names.key(y["name"]), (y["name"], y["tag"], y.get("website")))
    for k in exited:
        tags.pop(k, None)
    for c in db.execute(select(Company).where(Company.startup.is_not(None))).scalars():
        # Public / acquired companies are regular employers, whatever the source said.
        big = (c.everify_workforce or "").startswith(("5,000", "10,000"))
        if c.key in exited or (c.key not in tags and (not c.startup.startswith("VC:") or big)):
            c.startup = None
    db.flush()
    have = {c.key: c for c in db.execute(select(Company)).scalars()}
    for k, (name, tag, site) in tags.items():
        c = have.get(k)
        if c is None:
            names.company(db, name, website=site, startup=tag)
        elif c.startup != tag and not (c.startup or "").startswith("YC"):
            c.startup = tag
            names.refresh_signals(db, c)
    db.commit()
    global _EXITED
    _EXITED = exited
    return len(tags)


_EXITED: set[str] = set()


def _probe_targets(db: Session) -> list[str]:
    startups = [c.name for c in db.execute(select(Company).where(Company.startup.is_not(None))
                                           .order_by(Company.h1b_score.desc())).scalars()]
    sponsors = [s for (s,) in db.execute(select(Sponsor.name).where(Sponsor.score >= 60)
                                         .order_by(Sponsor.approvals.desc()).limit(600))]
    # Interleave so both groups get probed every day.
    out = []
    for i in range(max(len(startups), len(sponsors))):
        out += startups[i:i + 1] + sponsors[i:i + 1]
    return out


def run(progress=print) -> Result:
    r = Result()
    db = SessionLocal()
    try:
        n = refresh_startups(db)
        progress(f"Startup list: {n} YC / unicorn companies")
        store = Store(db, r)

        for name, fetch in (("SimplifyJobs", feeds.simplify), ("VC portfolio boards", feeds.vc_boards)):
            before = r.added
            listings, errors = fetch()
            r.errors += errors
            for x in listings:
                store.add(company=x.company, title=x.title, url=x.url, location=x.location,
                          description=None, posted=x.posted, source=x.source, startup=x.startup)
            db.commit()
            http.record(name, jobs=r.added - before, errors=errors, note=f"{len(listings)} listings")
            progress(f"{name}: {len(listings)} listings, {r.added - before} new cyber jobs")

        before = r.added
        jr, errors = jobright.fetch_all()
        r.errors += errors
        for j in jr:
            store.add(company=j.company, title=j.title, url=j.apply_url, location=j.location,
                      description=None, posted=j.date_posted, source="jobright")
        db.commit()
        http.record("Jobright lists", jobs=r.added - before, errors=errors, note=f"{len(jr)} rows")
        progress(f"Jobright: {len(jr)} rows, {r.added - before} new cyber jobs")

        found = board_mod.resolve(db, _probe_targets(db), limit=_NEW_PROBES)
        targets = board_mod.known(db)
        progress(f"Job boards: {len(targets)} known ({found} new today), fetching...")
        before, errs_before = r.added, len(r.errors)
        with ThreadPoolExecutor(max_workers=12) as pool:
            for fetched in pool.map(lambda t: fetch_company(t[1], t[2], t[0]), targets):
                r.errors += fetched.errors
                for j in fetched.jobs:
                    loc = j.location
                    if j.remote and loc and "remote" not in loc.lower():
                        loc += " (Remote)"
                    store.add(company=j.company, title=j.title, url=j.url,
                              location=loc or ("Remote" if j.remote else None),
                              description=j.description, posted=j.posted, source=j.platform)
                db.commit()
        http.record("Company job boards", jobs=r.added - before, errors=r.errors[errs_before:],
                    note=f"{len(targets)} boards, {r.filled} descriptions filled")
        progress(f"Job boards: {r.added - before} new cyber jobs, {r.filled} descriptions filled")
        names.merge_duplicates(db)
        log(db, "find", f"{r.added} new jobs ({r.cyber} cyber of {r.seen} seen)",
            by_source=r.by_source, errors=len(r.errors))
        db.commit()
    finally:
        http.save()
        db.close()
    return r


__all__ = ["Result", "run", "refresh_startups", "timedelta"]
