"""Import LinkedIn connections from LinkedIn's official data export.

LinkedIn -> Settings & Privacy -> Data privacy -> Get a copy of your data ->
"Connections". The download contains Connections.csv:

    Notes:
    "When exporting your connection data, you may notice ..."
    <blank>
    First Name,Last Name,URL,Email Address,Company,Position,Connected On

The app never logs into LinkedIn or scrapes it (that violates LinkedIn's terms
and risks the account); this file is the supported way to get the data.
Connections are stored as Contacts, upserted by profile URL.
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import crud, models

_RECRUITER = ("recruit", "talent", "sourcer", "people partner", "hr ",
              "human resources", "hiring")
_SECURITY = ("security", "cyber", "soc", "grc", "risk", "compliance",
             "threat", "incident", "forensic", "privacy", "iam", "identity")
_MANAGER = ("manager", "director", "head of", "lead", "vp", "chief", "ciso")


@dataclass
class LinkedInImportResult:
    rows: int = 0
    created: int = 0
    updated: int = 0
    companies: int = 0


def classify(position: str) -> models.ContactType:
    p = f" {(position or '').lower()} "
    is_sec = any(k in p for k in _SECURITY)
    if any(k in p for k in _RECRUITER):
        return models.ContactType.RECRUITER
    if is_sec and any(k in p for k in _MANAGER):
        return models.ContactType.HIRING_MANAGER
    if is_sec:
        return models.ContactType.CYBERSECURITY_EMPLOYEE
    return models.ContactType.EMPLOYEE


def _rows(raw: bytes) -> list[dict[str, str]]:
    text = raw.decode("utf-8-sig", errors="replace")
    lines = text.splitlines()
    start = next(
        (i for i, ln in enumerate(lines) if ln.lower().startswith("first name")),
        None,
    )
    if start is None:
        raise ValueError(
            "This doesn't look like LinkedIn's Connections.csv (no 'First Name' "
            "header row found)."
        )
    reader = csv.DictReader(io.StringIO("\n".join(lines[start:])))
    return [{(k or "").strip(): (v or "").strip() for k, v in r.items()}
            for r in reader]


def import_connections(db: Session, raw: bytes) -> LinkedInImportResult:
    result = LinkedInImportResult()
    companies: set[int] = set()
    existing = {
        c.linkedin_url: c for c in db.execute(
            select(models.Contact).where(models.Contact.linkedin_url.is_not(None))
        ).scalars()
    }
    for r in _rows(raw):
        name = f"{r.get('First Name', '')} {r.get('Last Name', '')}".strip()
        if not name:
            continue
        result.rows += 1
        url = r.get("URL") or None
        company = crud.get_or_create_company(db, r.get("Company"))
        if company is not None:
            companies.add(company.id)
        position = r.get("Position") or None
        fields = dict(
            name=name,
            title=position,
            email=r.get("Email Address") or None,
            company_id=company.id if company else None,
            contact_type=classify(position or ""),
            source="LinkedIn export",
        )
        contact = existing.get(url) if url else None
        if contact is None:
            contact = models.Contact(
                linkedin_url=url,
                notes=f"Connected on {r.get('Connected On', '')}".strip(),
                **fields,
            )
            db.add(contact)
            if url:
                existing[url] = contact
            result.created += 1
        else:
            for k, v in fields.items():
                setattr(contact, k, v)
            result.updated += 1
    db.commit()
    result.companies = len(companies)
    return result
