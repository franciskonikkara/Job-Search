"""Sponsor (H-1B company) listing and career-page link generation."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import bulletin, everify, models, schemas
from ..database import SessionLocal, get_db
from ..startups import import_yc, startup_search_links

router = APIRouter(prefix="/api/sponsors", tags=["sponsors"])

# A sponsor counts as "recent" if it filed/approved within this many years.
_RECENT_YEARS = 2


@router.get("", response_model=list[schemas.SponsorOut])
def list_sponsors(
    db: Session = Depends(get_db),
    search: str | None = Query(default=None),
    min_score: int = Query(default=0),
    recent_only: bool = Query(default=False),
    limit: int = Query(default=100, le=500),
):
    # Total approvals used as the tie-break so the strongest sponsors come
    # first among the many companies that reach score 100.
    total_appr = (
        models.Company.uscis_initial_approvals
        + models.Company.uscis_continuing_approvals
    )
    stmt = (
        select(models.Company)
        .where((models.Company.h1b_filings_total > 0)
               | (models.Company.sponsorship_score > 0))
        .order_by(
            models.Company.sponsorship_score.desc(),
            total_appr.desc(),
            models.Company.h1b_filings_total.desc(),
        )
    )
    if search:
        stmt = stmt.where(models.Company.name.ilike(f"%{search.lower()}%"))
    if min_score:
        stmt = stmt.where(models.Company.sponsorship_score >= min_score)
    if recent_only:
        cutoff = date.today().year - _RECENT_YEARS
        # Recent by either DOL recent filings or USCIS recent fiscal year.
        stmt = stmt.where(
            (models.Company.h1b_filings_recent > 0)
            | (func.coalesce(models.Company.uscis_last_fiscal_year, 0) >= cutoff)
        )
    stmt = stmt.limit(limit)
    rows = db.execute(stmt).scalars().all()
    everify.annotate(db, rows)
    return rows


@router.get("/startups", response_model=list[schemas.SponsorOut])
def list_startups(
    db: Session = Depends(get_db),
    search: str | None = Query(default=None),
    everify_only: bool = Query(default=False),
    limit: int = Query(default=200, le=1000),
):
    """YC startups that are hiring, H-1B sponsors / E-Verify employers first."""
    stmt = select(models.Company).where(models.Company.startup_source.is_not(None))
    if search:
        stmt = stmt.where(models.Company.name.ilike(f"%{search.lower()}%"))
    rows = db.execute(stmt).scalars().all()
    everify.annotate(db, rows)
    if everify_only:
        rows = [c for c in rows if c.everify_status == "Open"]
    rows.sort(key=lambda c: (-(c.sponsorship_score or 0),
                             c.everify_status != "Open", c.name))
    return rows[:limit]


@router.post("/startups/import")
def import_startups(db: Session = Depends(get_db)):
    return import_yc(db).__dict__


def _run_everify(ingest_id: int) -> None:
    db = SessionLocal()
    try:
        ing = db.get(models.DolIngest, ingest_id)

        def progress(i: int, n: int, rows: int) -> None:
            ing.status, ing.rows_read = "importing", rows
            ing.message = f"page {i} of {n}"
            db.commit()

        r = everify.import_everify(db, progress=progress)
        ing.status, ing.rows_read = "done", r.rows
        ing.companies_upserted = r.open_accounts
        ing.message = f"{r.rows:,} E-Verify employers ({r.open_accounts:,} open accounts)"
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        ing = db.get(models.DolIngest, ingest_id)
        ing.status, ing.message = "error", f"E-Verify import failed: {exc}"
        db.commit()
    finally:
        db.close()


@router.post("/everify/import", status_code=202)
def start_everify_import(background: BackgroundTasks, db: Session = Depends(get_db)):
    """Refresh E-Verify employers from e-verify.gov (~8 minutes, background).

    Progress shows in the Data tab's import list (GET /api/h1b/ingests).
    """
    ing = models.DolIngest(source_url=everify.PAGE_URL, filename="E-Verify employers",
                           status="pending")
    db.add(ing)
    db.commit()
    background.add_task(_run_everify, ing.id)
    return {"ingest_id": ing.id}


@router.get("/check")
def check_company(name: str = Query(..., min_length=2), db: Session = Depends(get_db)):
    """H-1B history and E-Verify status for any company name."""
    from ..job_sources import best_sponsor, sponsor_index

    sponsor = best_sponsor(sponsor_index(db), name)
    ev = everify.lookup(db, name) if everify.table_loaded(db) else None
    return {
        "query": name,
        "h1b": {"name": sponsor.name, "score": sponsor.sponsorship_score,
                "approvals": sponsor.approvals} if sponsor else None,
        "everify": {"name": ev.name, "dba": ev.dba, "status": ev.status,
                    "enrolled": ev.enrolled, "workforce": ev.workforce,
                    "states": ev.states} if ev else None,
        "everify_loaded": everify.table_loaded(db),
    }


@router.get("/startup-links", response_model=list[schemas.QueryOut])
def startup_links(role: str = Query(default="Security Engineer")):
    """Searches on startup job sites (Wellfound, hiring.cafe, YC) to open yourself."""
    return [{"label": q["label"], "query": role, "url": q["url"]}
            for q in startup_search_links(role)]


@router.get("/{company_id}/career-links", response_model=list[schemas.QueryOut])
def career_links(company_id: int, db: Session = Depends(get_db)):
    company = db.get(models.Company, company_id)
    if company is None:
        raise HTTPException(status_code=404, detail="Company not found")
    return [q.as_dict() for q in bulletin.build_career_page_queries(company.name)]


@router.get("/{company_id}/job-links", response_model=list[schemas.QueryOut])
def job_links(
    company_id: int,
    role: str = Query(default="Cybersecurity"),
    location_mode: str = Query(default="any"),
    db: Session = Depends(get_db),
):
    """Bulletin queries scoped to this sponsor (search jobs within it)."""
    company = db.get(models.Company, company_id)
    if company is None:
        raise HTTPException(status_code=404, detail="Company not found")
    queries = bulletin.build_job_queries(
        role, location_mode=location_mode, company=company.name,
    )
    return [q.as_dict() for q in queries]
