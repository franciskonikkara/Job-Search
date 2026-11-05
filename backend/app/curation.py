"""Build the curated daily list (default 50 jobs).

Hard filters (a job failing any is never picked):
  - not one of your target role families,
  - too senior for early career (Senior/Staff/Lead/Manager...),
  - the JD asks for more years than profile.max_years_experience,
  - the JD says no visa sponsorship / US citizens only (if enabled),
  - the JD needs a security clearance (if enabled),
  - outside the US (if us_only), or an excluded company,
  - already tracked as an application, or applied to / skipped on an
    earlier day.
Jobs picked on an earlier day that you didn't act on carry over after the
fresh jobs (keeping any tailored resume), so the list stays full.

Score (0-100):
  role fit 20 · seniority 15 · work authorization 30 (H-1B history, or 18 for
  an E-Verify employer, which can hire on STEM OPT) ·
  LinkedIn network 15 · resume keyword match 15 · freshness 5
At most profile.max_per_company jobs per company, so one big employer can't
fill the list.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from . import models
from .cyber_taxonomy import (
    categorize,
    early_career_level,
    is_cyber,
    min_years_required,
    requires_clearance,
    says_no_sponsorship,
)
from .everify import annotate as everify_annotate
from .job_sources import network_index
from .profile import load_profile, target_categories
from .referrals import contacts_for, template_drafts
from .resume_match import analyze
from .utils import normalize_name

_NON_US = re.compile(
    r"\b(canada|toronto|vancouver|montreal|ontario|united kingdom|\buk\b|"
    r"london|england|scotland|ireland|dublin|germany|berlin|munich|france|"
    r"paris|spain|madrid|barcelona|portugal|lisbon|netherlands|amsterdam|"
    r"poland|warsaw|india|bangalore|bengaluru|hyderabad|pune|mumbai|delhi|"
    r"gurgaon|chennai|singapore|australia|sydney|melbourne|japan|tokyo|"
    r"israel|tel aviv|mexico|brazil|sao paulo|argentina|colombia|"
    r"philippines|manila|korea|seoul|china|beijing|shanghai|hong kong|"
    r"taiwan|emea|apac|latam|europe|switzerland|zurich|sweden|stockholm|"
    r"denmark|norway|finland|romania|czech|prague|serbia|ukraine|uae|dubai|"
    r"south africa|new zealand|costa rica|vietnam|indonesia|malaysia)\b",
    re.IGNORECASE,
)
_US = re.compile(
    r"(?i:\b(?:united states|usa|u\.s\.?|us)\b)|"
    r"\b[A-Z][A-Za-z .]+,\s*(?:A[KLRZ]|C[AOT]|D[CE]|FL|GA|HI|I[ADLN]|K[SY]|LA|"
    r"M[ADEINOST]|N[CDEHJMVY]|O[HKR]|PA|RI|S[CD]|T[NX]|UT|V[AT]|W[AIVY])\b"
)


def is_us_location(loc: str | None) -> bool:
    """Unknown or plain 'Remote' counts as US; explicit foreign places don't."""
    if not loc:
        return True
    if _US.search(loc):
        return True
    return not _NON_US.search(loc)


# Work-authorization points for an E-Verify employer with no H-1B history
# (out of 30): a real OPT / STEM OPT option, but not a sponsorship signal.
_EVERIFY_POINTS = 18


@dataclass
class Candidate:
    job: models.Job
    score: int
    breakdown: dict
    reasons: list[str]
    ats: int | None
    contacts: list[models.Contact]


def _evaluate(job: models.Job, profile: dict, cats: set[str],
              network, excluded: set[str]) -> Candidate | None:
    company = job.company
    cname = company.name if company else ""
    if cname and normalize_name(cname) in excluded:
        return None
    desc = job.description or ""

    if not is_cyber(job.title):
        return None
    cat = categorize(job.title)
    if cats and cat not in cats:
        return None
    level = early_career_level(job.title)
    if level is None:
        return None
    years = min_years_required(desc)
    if years is not None and years > int(profile.get("max_years_experience") or 99):
        return None
    if profile.get("exclude_no_sponsorship") and says_no_sponsorship(desc):
        return None
    if profile.get("exclude_clearance") and requires_clearance(desc):
        return None
    if profile.get("us_only") and not is_us_location(job.location):
        return None
    if not profile.get("remote_ok", True) and "remote" in (job.location or "").lower():
        return None

    reasons: list[str] = [cat or "Cybersecurity"]
    b: dict[str, int] = {"role": 20}
    b["seniority"] = {"entry": 15, "early": 12, "unspecified": 10}[level]
    if level == "entry":
        reasons.append("entry-level title")
    if years is not None:
        reasons.append(f"asks {years}+ yrs")

    # Work authorization: H-1B history, or E-Verify enrollment (needed for
    # STEM OPT), whichever is stronger.
    sponsor = (company.sponsorship_score or 0) if company else 0
    everify = bool(company and company.everify_status == "Open")
    b["sponsor"] = max(round(sponsor * 0.30), _EVERIFY_POINTS if everify else 0)
    if company and sponsor:
        appr = (company.uscis_initial_approvals or 0) + (
            company.uscis_continuing_approvals or 0)
        reasons.append(f"H-1B score {sponsor}"
                       + (f" ({appr:,} approvals)" if appr else ""))
    elif not everify:
        reasons.append("no H-1B or E-Verify record found")
    if everify:
        reasons.append("E-Verify (OPT / STEM OPT ok)")
    if company and company.startup_source:
        reasons.append(f"{company.startup_source} startup")

    contacts = contacts_for(network, cname) if cname else []
    if contacts:
        strong = any(c.contact_type in (
            models.ContactType.CYBERSECURITY_EMPLOYEE,
            models.ContactType.HIRING_MANAGER,
            models.ContactType.RECRUITER) for c in contacts)
        b["network"] = 15 if strong else 10
        reasons.append(f"{len(network.lookup(cname))} LinkedIn connection(s)")
    else:
        b["network"] = 0

    ats = None
    resume = profile.get("resume_text") or ""
    if resume:
        ats = analyze(resume, f"{job.title}\n{desc}").overall
        b["resume"] = round(ats * 0.15)
    else:
        b["resume"] = 0

    seen = job.posted_date or job.date_discovered
    age = (date.today() - seen).days if seen else 99
    b["fresh"] = 5 if age <= 3 else 3 if age <= 7 else 1

    return Candidate(job=job, score=min(100, sum(b.values())), breakdown=b,
                     reasons=reasons, ats=ats, contacts=contacts)


def curate(db: Session, *, pick_date: date | None = None,
           rebuild: bool = False) -> list[models.DailyPick]:
    """Create today's picks (or return them if they already exist).

    rebuild=True drops today's untouched ('new') picks and refills the list;
    picks you already tailored, applied to or skipped are kept.
    """
    pick_date = pick_date or date.today()
    profile = load_profile()
    count = int(profile.get("daily_count") or 50)
    per_company = int(profile.get("max_per_company") or 3)

    existing = db.execute(
        select(models.DailyPick).where(models.DailyPick.pick_date == pick_date)
    ).scalars().all()
    if existing and not rebuild:
        return sorted(existing, key=lambda p: p.rank)
    if rebuild:
        db.execute(delete(models.DailyPick).where(
            models.DailyPick.pick_date == pick_date,
            models.DailyPick.status == "new",
        ))
        db.flush()
    kept = db.execute(
        select(models.DailyPick).where(models.DailyPick.pick_date == pick_date)
    ).scalars().all()

    # Earlier days' picks: applied/skipped jobs never come back; untouched ones
    # carry over (after today's fresh jobs) so the list stays full.
    earlier = db.execute(
        select(models.DailyPick).where(models.DailyPick.pick_date < pick_date)
        .order_by(models.DailyPick.pick_date)
    ).scalars().all()
    handled = {p.job_id for p in earlier if p.status in ("applied", "skipped")}
    carry_from: dict[int, models.DailyPick] = {
        p.job_id: p for p in earlier if p.job_id not in handled  # latest wins
    }
    today_ids = {p.job_id for p in kept}
    since = pick_date - timedelta(days=int(profile.get("candidate_days") or 21))
    jobs = db.execute(
        select(models.Job)
        .options(selectinload(models.Job.company))
        .where(models.Job.date_discovered >= since, ~models.Job.application.has())
    ).scalars().all()

    cats = target_categories(profile)
    network = network_index(db)
    everify_annotate(db, {j.company for j in jobs if j.company})
    excluded = {normalize_name(n) for n in profile.get("exclude_companies") or []}
    candidates = [
        c for j in jobs if j.id not in handled and j.id not in today_ids
        if (c := _evaluate(j, profile, cats, network, excluded)) is not None
    ]
    # Fresh jobs first, then carry-overs; best score first within each.
    candidates.sort(key=lambda c: (c.job.id in carry_from, -c.score, -(c.ats or 0)))

    per_co: dict[int | None, int] = {}
    for p in kept:
        per_co[p.job.company_id] = per_co.get(p.job.company_id, 0) + 1
    chosen: list[Candidate] = []
    for c in candidates:
        if len(kept) + len(chosen) >= count:
            break
        cid = c.job.company_id
        if per_co.get(cid, 0) >= per_company:
            continue
        per_co[cid] = per_co.get(cid, 0) + 1
        chosen.append(c)

    for c in chosen:
        cname = c.job.company.name if c.job.company else ""
        reasons = c.reasons
        pick = models.DailyPick(
            pick_date=pick_date, job_id=c.job.id, rank=0, score=c.score,
            breakdown=json.dumps(c.breakdown), ats_before=c.ats,
            referral_drafts=json.dumps(
                template_drafts(profile, c.job, cname, c.contacts)),
        )
        prev = carry_from.get(c.job.id)
        if prev is not None:
            reasons = reasons + [f"carried over from {prev.pick_date.isoformat()}"]
            if prev.status == "tailored":
                # Keep the work already done instead of tailoring again.
                pick.status = "tailored"
                pick.tailored_resume = prev.tailored_resume
                pick.tailored_resume_path = prev.tailored_resume_path
                pick.ats_after = prev.ats_after
                pick.cover_letter = prev.cover_letter
                pick.referral_drafts = prev.referral_drafts
        pick.reasons = " · ".join(reasons)
        db.add(pick)
    db.flush()

    # Renumber the whole day 1..N by score so kept picks don't leave gaps.
    picks = db.execute(select(models.DailyPick).where(
        models.DailyPick.pick_date == pick_date)).scalars().all()
    picks.sort(key=lambda p: (-p.score, -(p.ats_before or 0), p.id))
    for i, p in enumerate(picks, start=1):
        p.rank = i
    db.commit()
    return picks
