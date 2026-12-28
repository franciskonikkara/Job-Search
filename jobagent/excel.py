"""The spreadsheet view of the database: data/job-log.xlsx.

Rewritten after every daily run and whenever you click Export. Sheets:
Today, Applications, Contacts, Emails, Jobs (last 30 days), Activity.
The database stays the source of truth; edit statuses in the dashboard.
"""
from __future__ import annotations

import json
from datetime import date, timedelta

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import select

from .config import EXCEL_PATH
from .db import Application, Contact, Email, Event, Job, Pick, SessionLocal

_HEAD = PatternFill("solid", fgColor="1F2937")


def _sheet(wb: Workbook, title: str, header: list[str], rows: list[list], widths: list[int]):
    ws = wb.create_sheet(title)
    ws.append(header)
    for c in ws[1]:
        c.font, c.fill = Font(bold=True, color="FFFFFF"), _HEAD
    for r in rows:
        ws.append(r)
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical="top", wrap_text=isinstance(c.value, str)
                                    and len(c.value) > 60)
    return ws


def _link(ws, col: int) -> None:
    for row in ws.iter_rows(min_row=2, min_col=col, max_col=col):
        c = row[0]
        if isinstance(c.value, str) and c.value.startswith("http"):
            c.hyperlink, c.style = c.value, "Hyperlink"


def export(path: str = EXCEL_PATH) -> str:
    db = SessionLocal()
    try:
        wb = Workbook()
        wb.remove(wb.active)
        day = db.execute(select(Pick.day).order_by(Pick.day.desc())).scalars().first() or date.today()
        picks = db.execute(select(Pick).where(Pick.day == day).order_by(Pick.rank)).scalars().all()
        ws = _sheet(wb, f"Today {day:%b %d}",
                    ["#", "Bucket", "Company", "Title", "Location", "Score", "Fit", "ATS before",
                     "ATS after", "Status", "Startup", "H-1B score", "E-Verify", "Why", "Link",
                     "Resume file"],
                    [[k.rank, k.bucket, k.job.company.name, k.job.title, k.job.location, k.score,
                      k.fit_label, k.ats_before, k.ats_after, k.status, k.job.company.startup,
                      k.job.company.h1b_score, k.job.company.everify, k.reasons, k.job.url,
                      k.resume_path] for k in picks],
                    [4, 9, 26, 40, 22, 7, 9, 9, 9, 10, 16, 9, 9, 50, 40, 40])
        _link(ws, 15)

        apps = db.execute(select(Application).order_by(Application.applied_on.desc())).scalars().all()
        ws = _sheet(wb, "Applications",
                    ["Applied", "Company", "Title", "Status", "Follow up on", "Link", "Resume", "Notes"],
                    [[a.applied_on, a.company, a.title, a.status, a.follow_up_on, a.url,
                      a.resume_path, a.notes] for a in apps],
                    [12, 26, 40, 13, 13, 40, 30, 50])
        _link(ws, 6)

        cons = db.execute(select(Contact).order_by(Contact.found_on.desc())).scalars().all()
        ws = _sheet(wb, "Contacts",
                    ["Found", "Company", "Name", "Title", "Role", "Email", "Confidence", "LinkedIn",
                     "Source"],
                    [[c.found_on, c.company.name, c.name, c.title, c.role, c.email,
                      c.email_confidence, c.linkedin_url, c.source] for c in cons],
                    [12, 24, 22, 32, 14, 30, 10, 40, 10])
        _link(ws, 8)

        ems = db.execute(select(Email).order_by(Email.created.desc())).scalars().all()
        _sheet(wb, "Emails",
               ["Created", "Status", "Kind", "To", "Email", "Company", "Subject", "Body", "Sent at"],
               [[e.created, e.status, e.kind, e.contact.name, e.contact.email,
                 e.contact.company.name, e.subject, e.body, e.sent_at] for e in ems],
               [17, 9, 12, 20, 28, 22, 36, 70, 17])

        since = date.today() - timedelta(days=30)
        jobs = db.execute(select(Job).where(Job.first_seen >= since)
                          .order_by(Job.first_seen.desc())).scalars().all()
        ws = _sheet(wb, "Jobs (30 days)",
                    ["Found", "Company", "Title", "Location", "Category", "Source", "Startup",
                     "H-1B score", "E-Verify", "Link"],
                    [[j.first_seen, j.company.name, j.title, j.location, j.category, j.source,
                      j.company.startup, j.company.h1b_score, j.company.everify, j.url] for j in jobs],
                    [12, 26, 40, 22, 22, 12, 16, 9, 9, 40])
        _link(ws, 10)

        evs = db.execute(select(Event).order_by(Event.at.desc()).limit(1000)).scalars().all()
        _sheet(wb, "Activity", ["When", "What", "Detail", "Data"],
               [[e.at, e.kind, e.detail, e.data] for e in evs], [19, 20, 70, 50])
        wb.save(path)
        return path
    finally:
        db.close()


__all__ = ["export", "json"]
