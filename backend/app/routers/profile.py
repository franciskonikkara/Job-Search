"""Profile (preferences + master resume) and LinkedIn network endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends, File, HTTPException, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models
from ..database import get_db
from ..job_sources import best_sponsor, sponsor_index
from ..linkedin_import import import_connections
from ..profile import ROLE_FAMILIES, load_profile, save_profile

router = APIRouter(prefix="/api", tags=["profile"])


@router.get("/profile")
def get_profile():
    return {
        "profile": load_profile(),
        "role_families": {k: v["label"] for k, v in ROLE_FAMILIES.items()},
    }


@router.put("/profile")
def put_profile(updates: dict = Body(...)):
    return {"profile": save_profile(updates)}


@router.post("/network/import-linkedin")
async def import_linkedin(file: UploadFile = File(...), db: Session = Depends(get_db)):
    if not (file.filename or "").lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Upload LinkedIn's Connections.csv")
    try:
        r = import_connections(db, await file.read())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return r.__dict__


@router.get("/network/companies")
def network_companies(db: Session = Depends(get_db), limit: int = 300):
    """Companies where you have connections, most connections first."""
    rows = db.execute(
        select(models.Company, func.count(models.Contact.id).label("n"))
        .join(models.Contact, models.Contact.company_id == models.Company.id)
        .group_by(models.Company.id)
        .order_by(func.count(models.Contact.id).desc())
        .limit(limit)
    ).all()
    boards = {b.normalized_name: b for b in db.execute(select(models.ATSBoard)).scalars()}
    sponsors = sponsor_index(db)
    out = []
    for company, n in rows:
        contacts = sorted(company.contacts, key=lambda c: c.contact_type.value)
        board = boards.get(company.normalized_name)
        sponsor = best_sponsor(sponsors, company.name)
        out.append({
            "company": company.name,
            "connections": n,
            "security_people": sum(
                c.contact_type in (models.ContactType.CYBERSECURITY_EMPLOYEE,
                                   models.ContactType.HIRING_MANAGER) for c in contacts),
            "recruiters": sum(c.contact_type == models.ContactType.RECRUITER
                              for c in contacts),
            "sponsorship_score": sponsor.sponsorship_score if sponsor else 0,
            "sponsor_name": sponsor.name if sponsor else None,
            "job_board": f"{board.platform}:{board.slug}" if board and board.platform
            else ("none found" if board else "not checked yet"),
            "contacts": [{"name": c.name, "title": c.title,
                          "kind": c.contact_type.value,
                          "linkedin_url": c.linkedin_url} for c in contacts[:8]],
        })
    total = db.execute(select(func.count()).select_from(models.Contact)
                       .where(models.Contact.source == "LinkedIn export")).scalar_one()
    return {"total_connections": total, "companies": out}
