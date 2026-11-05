"""Today's curated job list: view, (re)build, tailor, autofill, track."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import date

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models
from ..curation import curate
from ..daily import ingest_day
from ..database import SessionLocal, get_db
from ..job_sources import gather_all
from ..profile import load_profile
from ..referrals import search_links

router = APIRouter(prefix="/api/daily", tags=["daily"])

_BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_ROOT = os.path.dirname(_BACKEND)
# Detached so the browser / Claude run outlives the request.
_DETACHED = (subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
             if sys.platform == "win32" else 0)


def _out(p: models.DailyPick) -> dict:
    job = p.job
    company = job.company
    return {
        "id": p.id,
        "rank": p.rank,
        "score": p.score,
        "status": p.status,
        "breakdown": json.loads(p.breakdown or "{}"),
        "reasons": p.reasons,
        "ats_before": p.ats_before,
        "ats_after": p.ats_after,
        "has_resume": bool(p.tailored_resume_path and os.path.exists(p.tailored_resume_path)),
        "tailored_resume": p.tailored_resume,
        "cover_letter": p.cover_letter,
        "referrals": json.loads(p.referral_drafts or "[]"),
        "search_links": search_links(company.name if company else "", job.title),
        "job": {
            "id": job.id,
            "title": job.title,
            "location": job.location,
            "url": job.job_url,
            "source": job.source,
            "posted_date": job.posted_date.isoformat() if job.posted_date else None,
            "description": job.description,
        },
        "company": {
            "name": company.name if company else None,
            "sponsorship_score": company.sponsorship_score if company else 0,
            "approvals": ((company.uscis_initial_approvals or 0)
                          + (company.uscis_continuing_approvals or 0)) if company else 0,
            "everify": company.everify_status if company else None,
            "everify_name": company.everify_name if company else None,
            "startup": company.startup_source if company else None,
        },
    }


@router.get("")
def list_picks(day: str | None = Query(default=None, alias="date"),
               db: Session = Depends(get_db)):
    d = date.fromisoformat(day) if day else date.today()
    picks = db.execute(
        select(models.DailyPick).where(models.DailyPick.pick_date == d)
    ).scalars().all()
    days = db.execute(
        select(models.DailyPick.pick_date).distinct()
        .order_by(models.DailyPick.pick_date.desc()).limit(30)
    ).scalars().all()
    return {
        "date": d.isoformat(),
        "target": int(load_profile().get("daily_count") or 50),
        "days": [x.isoformat() for x in days],
        "picks": [_out(p) for p in sorted(picks, key=lambda p: p.rank)],
    }


class CurateRequest(BaseModel):
    rebuild: bool = False


@router.post("/curate")
def curate_today(body: CurateRequest, db: Session = Depends(get_db)):
    picks = curate(db, rebuild=body.rebuild)
    return {"count": len(picks)}


def _gather_then_curate(run_id: int, use_jobspy: bool) -> None:
    db = SessionLocal()
    try:
        run = db.get(models.JobFetchRun, run_id)
        run.status = "running"
        db.commit()

        def progress(r) -> None:
            run.companies_queried, run.jobs_seen = r.companies_queried, r.jobs_seen
            run.cyber_matched, run.inserted = r.cyber_matched, r.inserted
            run.duplicates = r.duplicates
            db.commit()

        r = gather_all(db, use_jobspy=use_jobspy, progress=progress)
        progress(r)
        picks = curate(db, rebuild=True)
        run.status = "done"
        run.message = f"Added {r.inserted} new jobs; today's list has {len(picks)}."
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        run = db.get(models.JobFetchRun, run_id)
        if run is not None:
            run.status, run.message = "error", str(exc)
            db.commit()
    finally:
        db.close()


class GatherRequest(BaseModel):
    use_jobspy: bool = True


@router.post("/gather", status_code=202)
def gather(body: GatherRequest, background: BackgroundTasks,
           db: Session = Depends(get_db)):
    run = models.JobFetchRun(status="pending")
    db.add(run)
    db.commit()
    background.add_task(_gather_then_curate, run.id, body.use_jobspy)
    return {"run_id": run.id}


@router.post("/tailor", status_code=202)
def run_claude():
    """Start the Claude Code tailoring run for today's picks (takes a while)."""
    script = os.path.join(_ROOT, "scripts", "run_daily.ps1")
    subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
         "-File", script, "-SkipGather"],
        cwd=_ROOT, creationflags=_DETACHED,
    )
    log = os.path.join(_BACKEND, "data", "logs", f"daily-{date.today().isoformat()}.log")
    return {"started": True, "log": log}


@router.post("/ingest")
def ingest(db: Session = Depends(get_db)):
    r = ingest_day(db, date.today())
    return {"updated": r.updated, "missing": r.missing, "errors": r.errors}


def _pick(db: Session, pick_id: int) -> models.DailyPick:
    p = db.get(models.DailyPick, pick_id)
    if p is None:
        raise HTTPException(status_code=404, detail="Pick not found")
    return p


@router.post("/{pick_id}/autofill", status_code=202)
def autofill(pick_id: int, db: Session = Depends(get_db)):
    p = _pick(db, pick_id)
    if not p.job.job_url:
        raise HTTPException(status_code=400, detail="This job has no application URL")
    subprocess.Popen([sys.executable, "-m", "app.autofill", str(pick_id)],
                     cwd=_BACKEND, creationflags=_DETACHED)
    return {"started": True}


class StatusRequest(BaseModel):
    status: str  # applied | skipped | new | tailored


@router.post("/{pick_id}/status")
def set_status(pick_id: int, body: StatusRequest, db: Session = Depends(get_db)):
    if body.status not in ("applied", "skipped", "new", "tailored"):
        raise HTTPException(status_code=400, detail="Unknown status")
    p = _pick(db, pick_id)
    if body.status == "applied" and p.job.application is None:
        db.add(models.Application(
            job_id=p.job_id,
            status=models.ApplicationStatus.APPLIED,
            date_applied=date.today(),
            ats_match=p.ats_after or p.ats_before,
            application_url=p.job.job_url,
            notes=f"From daily list {p.pick_date.isoformat()} (#{p.rank})",
        ))
    p.status = body.status
    db.commit()
    return _out(p)


@router.get("/{pick_id}/resume")
def download_resume(pick_id: int, db: Session = Depends(get_db)):
    p = _pick(db, pick_id)
    if not p.tailored_resume_path or not os.path.exists(p.tailored_resume_path):
        raise HTTPException(status_code=404, detail="No tailored resume yet")
    return FileResponse(p.tailored_resume_path,
                        filename=os.path.basename(p.tailored_resume_path))
