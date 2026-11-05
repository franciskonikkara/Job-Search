"""Daily job gathering from every source, for the curated daily list.

Sources:
  1. Company career boards (Greenhouse / Lever / Ashby public APIs) for
       - the curated cyber-employer list (ats_directory.COMPANIES),
       - every company where you have a LinkedIn connection,
       - the top H-1B sponsors by sponsorship score,
       - YC startups that are hiring (startups.import_yc).
     Which board a company uses is probed once and cached (ATSBoard).
  2. Indeed + Google Jobs via JobSpy, one search per target-role term. These
     are kept only when the employer is an H-1B sponsor, in your network, a
     YC startup, or enrolled in E-Verify (so it can hire on STEM OPT),
     which is how Workday / custom-site employers (Amazon, Microsoft, banks)
     get covered. The employer's own apply link is preferred when present.

LinkedIn job search is deliberately not used: scraping LinkedIn breaks its
terms and risks your account.
"""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import requests
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import crud, models
from .ats_directory import _probe, default_companies
from .ats_fetch import ATSJob, fetch_company
from .company_match import CompanyIndex, core_tokens, match_keys
from .cyber_taxonomy import categorize, is_cyber
from .everify import lookup as everify_lookup
from .everify import table_loaded as everify_loaded
from .profile import ROLE_FAMILIES, load_profile
from .startups import startup_boards, website_slug
from .utils import normalize_name, normalize_title

log = logging.getLogger(__name__)

_BOARD_MAX_AGE_DAYS = 30
_TOP_SPONSORS = 150
_MIN_SPONSOR_SCORE_FOR_BOARDS = 40
_JOBSPY_MIN_SPONSOR_SCORE = 30
_WORKERS = 12


@dataclass
class GatherResult:
    companies_queried: int = 0
    jobs_seen: int = 0
    cyber_matched: int = 0
    inserted: int = 0
    duplicates: int = 0
    errors: list[str] = field(default_factory=list)


# --- Indexes -----------------------------------------------------------------

@dataclass(frozen=True)
class Sponsor:
    """Snapshot of a sponsor company row (safe to cache across sessions)."""
    id: int
    name: str
    sponsorship_score: int
    approvals: int
    sponsorship_status: models.SponsorshipStatus


_SPONSOR_TTL = 15 * 60
_sponsor_cache: tuple[float, CompanyIndex[Sponsor]] | None = None


def sponsor_index(db: Session) -> CompanyIndex[Sponsor]:
    """Index of every company with H-1B history (~160k), cached for 15 min."""
    global _sponsor_cache
    if _sponsor_cache and time.monotonic() - _sponsor_cache[0] < _SPONSOR_TTL:
        return _sponsor_cache[1]
    C = models.Company
    rows = db.execute(
        select(C.id, C.name, C.sponsorship_score,
               C.uscis_initial_approvals + C.uscis_continuing_approvals,
               C.sponsorship_status)
        .where((C.sponsorship_score > 0) | (C.h1b_filings_total > 0))
    ).all()
    idx: CompanyIndex[Sponsor] = CompanyIndex()
    idx.add_all((r[1], Sponsor(r[0], r[1], r[2] or 0, r[3] or 0, r[4])) for r in rows)
    _sponsor_cache = (time.monotonic(), idx)
    return idx


def best_sponsor(idx: CompanyIndex[Sponsor], name: str) -> Sponsor | None:
    hits = idx.lookup(name)
    if not hits:
        return None
    return max(hits, key=lambda c: (c.sponsorship_score, c.approvals))


def network_index(db: Session) -> CompanyIndex[models.Contact]:
    rows = db.execute(
        select(models.Contact).where(models.Contact.company_id.is_not(None))
    ).scalars().all()
    idx: CompanyIndex[models.Contact] = CompanyIndex()
    idx.add_all((c.company.name, c) for c in rows if c.company)
    return idx


# --- ATS board resolution (cached) ----------------------------------------------

def _candidate_slugs(name: str) -> list[str]:
    """Board slugs to try, built from the whole core name only.

    A first-word slug ("general" for General Motors) usually belongs to some
    other company, so it's only tried when the core name is a single word.
    """
    toks = [t for t in core_tokens(name) if t.isalnum()]
    if not toks or len(toks) > 4:
        return []
    cands = ["".join(toks)]
    if len(toks) > 1:
        cands.append("-".join(toks))
    return [c for c in dict.fromkeys(cands) if len(c) >= 4]


def _greenhouse_name_matches(slug: str, name: str) -> bool:
    """Greenhouse exposes the board's company name; make sure it's this one."""
    try:
        r = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}",
                         timeout=15)
        board_name = r.json().get("name", "") if r.status_code == 200 else ""
    except Exception:  # noqa: BLE001
        return False
    return bool(set(match_keys(board_name)) & set(match_keys(name)))


def _probe_company(name: str, extra_slugs: tuple[str, ...] = ()
                   ) -> tuple[str | None, str | None]:
    for slug in dict.fromkeys([*_candidate_slugs(name), *extra_slugs]):
        for platform in ("greenhouse", "lever", "ashby"):
            if not _probe(platform, slug):
                continue
            if platform == "greenhouse" and not _greenhouse_name_matches(slug, name):
                continue
            return platform, slug
    return None, None


def resolve_boards(db: Session, names: list[str],
                   hints: dict[str, list[str]] | None = None
                   ) -> list[tuple[str, str, str]]:
    """(name, platform, slug) for each name that has a board, probing as needed.

    hints: extra slugs to try per name (e.g. a startup's website domain).
    """
    hints = hints or {}
    cutoff = date.today() - timedelta(days=_BOARD_MAX_AGE_DAYS)
    by_norm = {normalize_name(n): n for n in names if n and normalize_name(n)}
    cached = {
        b.normalized_name: b for b in db.execute(
            select(models.ATSBoard).where(
                models.ATSBoard.normalized_name.in_(list(by_norm)))
        ).scalars()
    }
    to_probe = [n for norm, n in by_norm.items()
                if norm not in cached or cached[norm].checked_at < cutoff]
    if to_probe:
        with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
            probed = list(pool.map(
                lambda n: _probe_company(n, tuple(hints.get(n, ()))), to_probe))
        for name, (platform, slug) in zip(to_probe, probed):
            norm = normalize_name(name)
            row = cached.get(norm) or models.ATSBoard(
                company_name=name, normalized_name=norm)
            row.platform, row.slug, row.checked_at = platform, slug, date.today()
            db.add(row)
            cached[norm] = row
        db.commit()
    return [(by_norm[n], b.platform, b.slug) for n, b in cached.items()
            if b.platform and b.slug and n in by_norm]


def board_targets(db: Session) -> list[tuple[str, str, str]]:
    """Curated boards + boards for network companies, top sponsors, startups."""
    targets = default_companies()
    network_names = db.execute(
        select(models.Company.name)
        .join(models.Contact, models.Contact.company_id == models.Company.id)
        .group_by(models.Company.id)
    ).scalars().all()
    sponsor_names = db.execute(
        select(models.Company.name)
        .where(models.Company.sponsorship_score >= _MIN_SPONSOR_SCORE_FOR_BOARDS)
        .order_by(
            models.Company.sponsorship_score.desc(),
            (models.Company.uscis_initial_approvals
             + models.Company.uscis_continuing_approvals).desc(),
        )
        .limit(_TOP_SPONSORS)
    ).scalars().all()
    startups = startup_boards(db)
    hints = {c.name: [s] for c in startups if (s := website_slug(c.website))}
    names = list(network_names) + list(sponsor_names) + [c.name for c in startups]
    have = {(p, s) for _, p, s in targets}
    for name, plat, slug in resolve_boards(db, names, hints):
        if (plat, slug) not in have:
            targets.append((name, plat, slug))
            have.add((plat, slug))
    return targets


# --- Storing jobs ----------------------------------------------------------------

def _parse_posted(raw) -> date | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    s = str(raw)
    if s.isdigit():  # Lever: epoch milliseconds
        return datetime.fromtimestamp(int(s) / 1000, tz=timezone.utc).date()
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
    except ValueError:
        return None


class JobStore:
    """Inserts jobs with de-duplication and sponsor linking."""

    def __init__(self, db: Session, sponsors: CompanyIndex[Sponsor]):
        self.db = db
        self.sponsors = sponsors
        self.urls = set(db.execute(
            select(models.Job.job_url).where(models.Job.job_url.is_not(None))
        ).scalars())
        # Jobs stored before descriptions were fetched: fill them in when seen.
        self.needs_desc = dict(db.execute(
            select(models.Job.job_url, models.Job.id).where(
                models.Job.job_url.is_not(None), models.Job.description.is_(None))
        ).all())
        self.keys = {
            (cid, t) for cid, t in db.execute(
                select(models.Job.company_id, models.Job.normalized_title))
        }

    def company_for(self, name: str) -> Sponsor | models.Company | None:
        # A startup's own record wins over a fuzzy sponsor match, so
        # "Lucid (YC W25)" isn't credited with Lucid Motors' H-1B history.
        exact = self.db.execute(select(models.Company).where(
            models.Company.normalized_name == normalize_name(name),
            models.Company.startup_source.is_not(None))).scalar_one_or_none()
        if exact is not None:
            return exact
        return best_sponsor(self.sponsors, name) or crud.get_or_create_company(
            self.db, name)

    def add(self, *, company_name: str, title: str, url: str | None,
            location: str | None, description: str | None, posted,
            source: str, result: GatherResult) -> bool:
        if not title or not is_cyber(title):
            return False
        result.cyber_matched += 1
        company = self.company_for(company_name)
        cid = company.id if company else None
        key = (cid, normalize_title(title))
        if (url and url in self.urls) or key in self.keys:
            result.duplicates += 1
            job_id = self.needs_desc.pop(url, None) if url and description else None
            if job_id is not None:
                job = self.db.get(models.Job, job_id)
                job.description = description
                job.posted_date = job.posted_date or _parse_posted(posted)
            return False
        cat = categorize(title)
        spons = company.sponsorship_status if company else None
        self.db.add(models.Job(
            company_id=cid,
            title=title.strip(),
            normalized_title=key[1],
            description=description,
            location=location,
            job_url=url,
            source=source + (f":{cat}" if cat else ""),
            sponsorship_status=spons or models.SponsorshipStatus.UNKNOWN,
            sponsorship_evidence=models.SponsorshipEvidence.COMPANY_CAREER_PAGE,
            posted_date=_parse_posted(posted),
        ))
        if url:
            self.urls.add(url)
        self.keys.add(key)
        result.inserted += 1
        return True


def _location(job: ATSJob) -> str | None:
    if job.location:
        if job.remote and "remote" not in job.location.lower():
            return job.location + " (Remote)"
        return job.location
    return "Remote" if job.remote else None


# --- Gathering -------------------------------------------------------------------

def gather_boards(db: Session, store: JobStore, result: GatherResult,
                  progress=None) -> None:
    targets = board_targets(db)

    def fetch(t):
        name, platform, slug = t
        return fetch_company(platform, slug, name)

    with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
        for fetched in pool.map(fetch, targets):
            result.companies_queried += 1
            result.errors.extend(fetched.errors)
            for job in fetched.jobs:
                result.jobs_seen += 1
                store.add(
                    company_name=job.company, title=job.title, url=job.url,
                    location=_location(job), description=job.description,
                    posted=job.posted, source=f"ats:{job.platform}",
                    result=result,
                )
            if progress is not None:
                progress(result)
    db.commit()


def gather_jobspy(db: Session, store: JobStore, network: CompanyIndex,
                  result: GatherResult, progress=None) -> None:
    try:
        from jobspy import scrape_jobs
    except ImportError:
        result.errors.append("jobspy not installed; skipped Indeed/Google")
        return
    profile = load_profile()
    startup_names: CompanyIndex[bool] = CompanyIndex()
    startup_names.add_all((c.name, True) for c in startup_boards(db))
    everify_ok = everify_loaded(db)
    terms: list[str] = []
    for key in profile.get("target_roles") or []:
        terms.extend(ROLE_FAMILIES.get(key, {}).get("search_terms", []))

    for term in dict.fromkeys(terms):
        try:
            df = scrape_jobs(
                site_name=["indeed", "google"],
                search_term=term,
                google_search_term=f"{term} jobs in United States since 3 days ago",
                location="United States",
                country_indeed="USA",
                results_wanted=40,
                hours_old=72,
                description_format="markdown",
                verbose=0,
            )
        except Exception as exc:  # noqa: BLE001 - one bad term shouldn't stop the run
            result.errors.append(f"jobspy:{term} {exc}")
            continue
        for row in df.fillna("").to_dict("records"):
            result.jobs_seen += 1
            company = str(row.get("company") or "").strip()
            if not company:
                continue
            sponsor = best_sponsor(store.sponsors, company)
            keep = (
                (sponsor is not None
                 and sponsor.sponsorship_score >= _JOBSPY_MIN_SPONSOR_SCORE)
                or bool(network.lookup(company))
                or startup_names.lookup(company)
                or (everify_ok and (hit := everify_lookup(db, company)) is not None
                    and hit.status == "Open")
            )
            if not keep:
                continue
            url = row.get("job_url_direct") or row.get("job_url") or None
            store.add(
                company_name=company, title=str(row.get("title") or ""),
                url=url, location=str(row.get("location") or "") or None,
                description=str(row.get("description") or "") or None,
                posted=row.get("date_posted") or None,
                source=f"jobspy:{row.get('site', '')}", result=result,
            )
        db.commit()
        if progress is not None:
            progress(result)


def gather_all(db: Session, *, use_jobspy: bool = True, progress=None) -> GatherResult:
    result = GatherResult()
    sponsors = sponsor_index(db)
    store = JobStore(db, sponsors)
    gather_boards(db, store, result, progress)
    if use_jobspy:
        gather_jobspy(db, store, network_index(db), result, progress)
    db.commit()
    return result
