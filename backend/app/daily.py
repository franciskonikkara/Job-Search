"""Hand-off between the app and the daily Claude Code run.

    export  -> data/daily/<date>/picks.json      (what Claude reads)
    Claude  -> data/daily/<date>/out/<pick_id>.json  (what Claude writes)
    ingest  -> DailyPick rows updated, .docx resumes rendered

Output file shape (one per pick):
    {
      "resume_markdown": "# Name\\n...",      # full tailored resume
      "cover_letter": "Dear ...",              # optional
      "referrals": [                           # one per person to contact
        {"name": "...", "linkedin_url": "...", "kind": "...",
         "subject": "...", "message": "..."}
      ]
    }
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models
from .config import get_settings
from .job_sources import network_index
from .profile import full_name, load_profile
from .referrals import contacts_for, search_links
from .resume_docx import markdown_to_docx
from .resume_match import analyze

settings = get_settings()


def day_dir(pick_date: date) -> str:
    return os.path.join(settings.data_dir, "daily", pick_date.isoformat())


def _picks(db: Session, pick_date: date) -> list[models.DailyPick]:
    return sorted(db.execute(
        select(models.DailyPick).where(models.DailyPick.pick_date == pick_date)
    ).scalars().all(), key=lambda p: p.rank)


def export_day(db: Session, pick_date: date, *, only_untailored: bool = True) -> str:
    profile = load_profile()
    network = network_index(db)
    out_dir = os.path.join(day_dir(pick_date), "out")
    os.makedirs(out_dir, exist_ok=True)
    items = []
    for p in _picks(db, pick_date):
        if only_untailored and p.status != "new":
            continue
        job = p.job
        cname = job.company.name if job.company else ""
        match = analyze(profile.get("resume_text") or "", f"{job.title}\n{job.description or ''}")
        items.append({
            "pick_id": p.id,
            "rank": p.rank,
            "company": cname,
            "title": job.title,
            "location": job.location,
            "url": job.job_url,
            "description": job.description or "",
            "matched_skills": match.matched_skills,
            "missing_skills": match.missing_skills,
            "contacts": [
                {"name": c.name, "title": c.title, "kind": c.contact_type.value,
                 "linkedin_url": c.linkedin_url}
                for c in contacts_for(network, cname)
            ],
            "search_links": search_links(cname, job.title),
            "output_file": os.path.abspath(os.path.join(out_dir, f"{p.id}.json")),
        })
    path = os.path.join(day_dir(pick_date), "picks.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({
            "date": pick_date.isoformat(),
            "candidate": {
                "name": full_name(profile),
                "background": profile.get("background"),
                "requires_sponsorship": profile.get("requires_sponsorship"),
                "resume_text": profile.get("resume_text"),
            },
            "picks": items,
        }, fh, indent=2, ensure_ascii=False)
    return os.path.abspath(path)


def _safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")[:40]


@dataclass
class IngestResult:
    updated: int = 0
    missing: int = 0
    errors: list[str] = field(default_factory=list)


def ingest_day(db: Session, pick_date: date) -> IngestResult:
    result = IngestResult()
    profile = load_profile()
    out_dir = os.path.join(day_dir(pick_date), "out")
    res_dir = os.path.join(day_dir(pick_date), "resumes")
    os.makedirs(res_dir, exist_ok=True)
    for p in _picks(db, pick_date):
        path = os.path.join(out_dir, f"{p.id}.json")
        if not os.path.exists(path):
            if p.status == "new":
                result.missing += 1
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            resume_md = (data.get("resume_markdown") or "").strip()
            if not resume_md:
                raise ValueError("resume_markdown is empty")
            job = p.job
            cname = job.company.name if job.company else "Company"
            name = _safe(full_name(profile)) or "Resume"
            docx_path = os.path.join(
                res_dir, f"{name}_Resume_{_safe(cname)}_{p.id}.docx")
            markdown_to_docx(resume_md, docx_path)
            jd = f"{job.title}\n{job.description or ''}"
            p.tailored_resume = resume_md
            p.tailored_resume_path = os.path.abspath(docx_path)
            p.ats_after = analyze(resume_md, jd).overall
            if p.ats_before is None:
                p.ats_before = analyze(profile.get("resume_text") or "", jd).overall
            p.cover_letter = data.get("cover_letter") or None
            if data.get("referrals"):
                p.referral_drafts = json.dumps(data["referrals"])
            if p.status == "new":
                p.status = "tailored"
            result.updated += 1
        except Exception as exc:  # noqa: BLE001 - report and continue with the rest
            result.errors.append(f"pick {p.id}: {exc}")
    db.commit()
    return result
