"""Step 2: filter and rank, then pick the day's list (80% regular, 20% startups).

Hard filters first: your role families, early-career level, years asked within
your limit, no "no sponsorship" / citizens-only / clearance wording, not a
defense / military / federal-agency employer or job, US or remote, not a staffing agency, not already applied to or skipped, link not dead.

Score (0-100):
  role match 20 · seniority 15 · visa 30 (H-1B history, or E-Verify for STEM OPT)
  · resume match 25 (keyword overlap with the posting) · freshness 10
Jobs you saved yourself (Save-job button) always come first.

The list: daily_count jobs, startup_share of them (default 10 of 50) from
startups and unicorns (YC, VC-backed, $1B+ private), the rest from regular
employers, at most max_per_company per company. A bucket that runs short is
filled from the other one, and the day's note says so.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from . import liveness
from .config import load_profile, target_categories
from .db import Application, Job, Pick, log
from .names import normalize
from .resume_match import analyze
from .roles import (early_career_level, family_kind, is_staffing_agency, is_us_location,
                    min_years_required, requires_clearance, says_no_sponsorship,
                    is_defense_employer, government_work)

_DONE = ("applied", "skipped", "closed")
_MIN_DESC = 300


@dataclass
class Candidate:
    job: Job
    score: int
    breakdown: dict
    reasons: list[str]
    ats: int | None
    startup: bool


def evaluate(job: Job, p: dict, cats: set[str]) -> Candidate | None:
    c = job.company
    desc = job.description or ""
    saved = job.source == "saved"
    level = early_career_level(job.title)
    years = min_years_required(desc)
    if not saved:
        if normalize(c.name) in {normalize(x) for x in p.get("exclude_companies") or []}:
            return None
        if is_staffing_agency(c.name) or not family_kind(job.title):
            return None
        if cats and job.category not in cats:
            return None
        if level is None:
            return None
        if years is not None and years > int(p.get("max_years_experience") or 99):
            return None
        if p.get("exclude_no_sponsorship") and says_no_sponsorship(desc):
            return None
        if p.get("exclude_clearance", True) and requires_clearance(desc, job.title):
            return None
        if p.get("exclude_defense", True) and (
                is_defense_employer(c.name) or government_work(job.title, desc)):
            return None
        if p.get("us_only") and not is_us_location(job.location):
            return None
        if not p.get("remote_ok", True) and "remote" in (job.location or "").lower():
            return None

    # Security roles first; DevOps / cloud and Python roles fill in behind them.
    kind = family_kind(job.title) or "cyber"
    b: dict[str, int] = {"role": 20 if kind == "cyber" else 14}
    reasons = ["saved by you"] if saved else []
    reasons.append(job.category or "Cybersecurity")
    level = level or "unspecified"
    b["seniority"] = {"entry": 15, "early": 12, "unspecified": 10}[level]
    if level == "entry":
        reasons.append("entry-level")
    if years is not None:
        reasons.append(f"asks {years}+ yrs")

    everify = c.everify == "Open"
    b["visa"] = max(round(c.h1b_score * 0.30), 18 if everify else 0)
    if c.h1b_score:
        reasons.append(f"H-1B score {c.h1b_score} ({c.h1b_approvals:,} approvals)")
    if everify:
        reasons.append("E-Verify (STEM OPT)")
    if not c.h1b_score and not everify:
        reasons.append("no H-1B / E-Verify record")
    if c.startup:
        reasons.append(c.startup)

    ats = None
    resume = p.get("resume_text") or ""
    if len(desc) < _MIN_DESC:
        # No posting text: the years / sponsorship / clearance filters couldn't
        # run and Claude has nothing to tailor to, so these rank lower.
        b["resume"] = 0
        b["unknown"] = -10
        reasons.append("no description yet (paste it to tailor)")
    elif resume:
        ats = analyze(resume, f"{job.title}\n{desc}").overall
        b["resume"] = round(ats * 0.25)
    else:
        b["resume"] = 0

    seen = job.posted or job.first_seen
    age = (date.today() - seen).days if seen else 99
    b["fresh"] = 10 if age <= 3 else 7 if age <= 7 else 4 if age <= 14 else 1
    score = 100 if saved else min(100, sum(b.values()))
    return Candidate(job, score, b, reasons, ats, bool(c.startup))


def _candidates(db: Session, p: dict, day: date, exclude: set[int]) -> list[Candidate]:
    since = day - timedelta(days=int(p.get("candidate_days") or 21))
    applied_urls = {u for (u,) in db.execute(select(Application.url)) if u}
    applied_ids = {i for (i,) in db.execute(select(Application.job_id)) if i}
    handled = {i for (i,) in db.execute(select(Pick.job_id).where(Pick.status.in_(_DONE)))}
    jobs = db.execute(select(Job).options(selectinload(Job.company))
                      .where(Job.first_seen >= since)).scalars().all()
    cats = target_categories(p)
    out = []
    for j in jobs:
        if (j.id in exclude or j.id in handled or j.id in applied_ids or j.url in applied_urls
                or j.link_status == "dead"):
            continue
        c = evaluate(j, p, cats)
        if c:
            out.append(c)
    out.sort(key=lambda c: (c.job.source != "saved", -c.score, -(c.ats or 0)))
    return out


def _choose(cands: list[Candidate], n_startup: int, n_regular: int, per_co: dict,
            cap: int) -> tuple[list[Candidate], list[Candidate]]:
    s, r = [], []
    for c in cands:
        cid = c.job.company_id
        if per_co.get(cid, 0) >= cap and c.job.source != "saved":
            continue
        if c.startup and len(s) < n_startup:
            s.append(c)
        elif not c.startup and len(r) < n_regular:
            r.append(c)
        else:
            continue
        per_co[cid] = per_co.get(cid, 0) + 1
    return s, r


def build(db: Session, day: date | None = None, check_links: bool = True) -> dict:
    """(Re)build the day's list. Picks you tailored, applied to or skipped stay."""
    day = day or date.today()
    p = load_profile()
    total = int(p.get("daily_count") or 50)
    want_startup = round(total * float(p.get("startup_share") or 0.2))
    cap = int(p.get("max_per_company") or 3)

    db.execute(delete(Pick).where(Pick.day == day, Pick.status == "new"))
    db.flush()
    note = ""
    for _ in range(3):  # refill after removing closed postings
        kept = db.execute(select(Pick).where(Pick.day == day)).scalars().all()
        active = [k for k in kept if k.status != "closed"]
        per_co: dict[int, int] = {}
        for k in active:
            per_co[k.job.company_id] = per_co.get(k.job.company_id, 0) + 1
        have_s = sum(k.bucket == "startup" for k in active)
        need_s = max(0, want_startup - have_s)
        need_r = max(0, total - want_startup - (len(active) - have_s))
        cands = _candidates(db, p, day, {k.job_id for k in kept})
        s, r = _choose(cands, need_s, need_r, dict(per_co), cap)
        # A short bucket is filled from the other one.
        short = (need_s - len(s)) + (need_r - len(r))
        if short > 0:
            used = {c.job.id for c in s + r}
            pc = dict(per_co)
            for c in s + r:
                pc[c.job.company_id] = pc.get(c.job.company_id, 0) + 1
            extra = [c for c in cands if c.job.id not in used]
            more_s, more_r = _choose(extra, short if len(s) == need_s else 0,
                                     short if len(r) == need_r else 0, pc, cap)
            if len(s) < need_s:
                note = f"Only {have_s + len(s)} startup jobs passed the filters; filled with regular jobs."
            elif len(r) < need_r:
                note = "Not enough regular jobs passed the filters; filled with startup jobs."
            s, r = s + more_s, r + more_r
        prev = {pk.job_id: pk for pk in db.execute(
            select(Pick).where(Pick.day < day, Pick.status == "tailored")).scalars()}
        new = []
        for c in s + r:
            pick = Pick(day=day, job_id=c.job.id, rank=0, score=c.score,
                        bucket="startup" if c.startup else "regular",
                        reasons=" · ".join(c.reasons), ats_before=c.ats)
            old = prev.get(c.job.id)
            if old:  # tailored on an earlier day: keep that work
                for f in ("status", "resume_md", "resume_path", "cover_letter", "answers", "fit",
                          "fit_label", "checks", "ats_after", "injection"):
                    setattr(pick, f, getattr(old, f))
            db.add(pick)
            new.append(pick)
        db.flush()
        if not check_links or not new:
            break
        for pk in new:
            db.refresh(pk)
        verdicts = liveness.check([pk.job for pk in new])
        dead = [pk for pk in new if pk.job.link_status == "dead"]
        for pk in dead:
            db.delete(pk)
        db.flush()
        if not dead:
            break
        log(db, "links_checked", f"{verdicts}; replacing {len(dead)} closed postings")

    picks = db.execute(select(Pick).where(Pick.day == day)).scalars().all()
    picks.sort(key=lambda k: (k.job.source != "saved", -k.score, -(k.ats_before or 0), k.id))
    for i, k in enumerate(picks, 1):
        k.rank = i
    counts = {"total": len(picks), "startup": sum(k.bucket == "startup" for k in picks),
              "regular": sum(k.bucket == "regular" for k in picks), "note": note}
    log(db, "list_built", f"{day}: {counts['regular']} regular + {counts['startup']} startup",
        **counts)
    db.commit()
    _save_note(day, counts)
    return counts


def _save_note(day: date, counts: dict) -> None:
    import os

    from .config import DAILY
    d = os.path.join(DAILY, day.isoformat())
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "list.json"), "w", encoding="utf-8") as fh:
        json.dump(counts, fh)


def add_saved(db: Session, job: Job, day: date | None = None) -> Pick:
    """Put a job you saved at the top of today's list."""
    day = day or date.today()
    c = evaluate(job, load_profile(), set())
    pick = db.execute(select(Pick).where(Pick.day == day, Pick.job_id == job.id)).scalar_one_or_none()
    if pick is None:
        pick = Pick(day=day, job_id=job.id, rank=0, score=c.score, status="new",
                    bucket="startup" if c.startup else "regular")
        db.add(pick)
    pick.score, pick.reasons, pick.ats_before = c.score, " · ".join(c.reasons), c.ats
    db.flush()
    picks = db.execute(select(Pick).where(Pick.day == day)).scalars().all()
    picks.sort(key=lambda k: (k.job.source != "saved", -k.score, -(k.ats_before or 0), k.id))
    for i, k in enumerate(picks, 1):
        k.rank = i
    log(db, "job_saved", f"{job.title} at {job.company.name}", job_id=job.id)
    db.commit()
    return pick
