"""Steps 5 and 7: outreach drafts, sending on your approval, follow-ups, replies.

Drafts: Claude writes a personal email for each contact during the daily run
(mentioning the role and one specific thing about the person). Where it
didn't, a short template draft is made so nothing is missing. Contacts
without an email get a LinkedIn connection note (under 300 characters) to
send yourself.

Sending happens only when you click Send on a draft in the dashboard:
  * with SMTP set up in .env (e.g. a Gmail app password), the app sends it;
  * otherwise the button opens the draft in your mail app (mailto:) and you
    press Send there.
Replies: with IMAP set up, the inbox is checked for replies from the
companies you applied to; clear rejections and interview requests update the
application, everything else is just logged for you to read.
"""
from __future__ import annotations

import email
import imaplib
import re
import smtplib
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from email.utils import parseaddr

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import env, full_name, load_profile
from .contacts import short_name
from .db import Application, Contact, Email, Pick, log


def _first(name: str) -> str:
    return (name or "").split()[0] if name else "there"


def template(contact: Contact, pick: Pick, profile: dict) -> tuple[str, str, str]:
    """(kind, subject, body) when Claude didn't draft one."""
    co = short_name(pick.job.company.name)
    me = full_name(profile)
    bg = profile.get("background") or "a cybersecurity graduate student"
    role = pick.job.title
    if not contact.email:
        note = (f"Hi {_first(contact.name)}, I'm {bg} and just applied for {role} at {co}. "
                f"I'd love to connect and learn how your team works.")
        return "linkedin_note", f"LinkedIn note to {contact.name}", note[:300]
    ask = {"recruiter": "Would you be the right person to talk to about it, or could you point me "
                        "to whoever is hiring for it?",
           "hiring_manager": "If you're hiring for this team, I'd value 15 minutes to hear what "
                             "you're looking for.",
           "team": "I'd really appreciate hearing what the work is like on your team, or a "
                   "referral if you think I'd be a fit."}.get(contact.role, "")
    body = (f"Hi {_first(contact.name)},\n\nI'm {me}, {bg}. I've applied for the {role} role at "
            f"{co} and wanted to reach out directly.\n\n{ask}\n\nThank you,\n{me}\n"
            f"{profile.get('linkedin_url') or ''}")
    return "intro", f"{role} application: {me}", body


def ensure_drafts(db: Session, pick: Pick, contacts: list[Contact]) -> int:
    """Template drafts for contacts that don't have one for this pick yet."""
    p = load_profile()
    # One message per person: anyone already drafted or written to (about any
    # role) is skipped, so a recruiter isn't emailed once per opening.
    have = {e.contact_id for e in db.execute(select(Email).where(
        Email.contact_id.in_([c.id for c in contacts]), Email.kind != "follow_up",
        Email.status.in_(("draft", "sent")))).scalars()}
    n = 0
    for c in contacts:
        if c.id in have:
            continue
        kind, subject, body = template(c, pick, p)
        db.add(Email(contact_id=c.id, pick_id=pick.id, kind=kind, subject=subject, body=body))
        n += 1
    return n


def smtp_ready() -> bool:
    return bool(env("SMTP_HOST") and env("SMTP_USER") and env("SMTP_PASSWORD"))


def send(db: Session, email_id: int) -> Email:
    """Send one approved draft (called only from your click in the dashboard)."""
    e = db.get(Email, email_id)
    if e is None or e.status == "sent":
        raise ValueError("Draft not found or already sent")
    if e.kind == "linkedin_note" or not e.contact.email:
        raise ValueError("This contact has no email: send the note on LinkedIn yourself")
    if not smtp_ready():
        raise ValueError("SMTP isn't set up (see .env.example); use 'Open in mail app' instead")
    msg = EmailMessage()
    msg["From"] = env("SMTP_FROM") or env("SMTP_USER")
    msg["To"] = e.contact.email
    msg["Subject"] = e.subject
    msg.set_content(e.body)
    try:
        with smtplib.SMTP(env("SMTP_HOST"), int(env("SMTP_PORT", "587")), timeout=30) as s:
            s.starttls()
            s.login(env("SMTP_USER"), env("SMTP_PASSWORD"))
            s.send_message(msg)
    except Exception as exc:  # noqa: BLE001
        e.error = str(exc)[:500]
        db.commit()
        raise
    mark_sent(db, e, "smtp")
    return e


def mark_sent(db: Session, e: Email, how: str) -> None:
    e.status, e.sent_at, e.error = "sent", datetime.now(), None
    log(db, "email_sent", f"{e.subject} -> {e.contact.name} ({how})",
        job_id=e.pick.job_id if e.pick else None)
    db.commit()


def follow_up_drafts(db: Session) -> int:
    """Follow-up drafts for applications with no news after follow_up_days."""
    days = int(load_profile().get("follow_up_days") or 10)
    p = load_profile()
    me = full_name(p)
    n = 0
    for a in db.execute(select(Application).where(Application.status == "applied")).scalars():
        due = a.follow_up_on or (a.applied_on + timedelta(days=days))
        if due > date.today():
            continue
        from .names import key as name_key
        from .db import Company
        co = db.execute(select(Company).where(Company.key == name_key(a.company))).scalar_one_or_none()
        if co is None:
            continue
        for c in db.execute(select(Contact).where(Contact.company_id == co.id,
                                                  Contact.email.is_not(None))).scalars():
            exists = db.execute(select(Email).where(Email.contact_id == c.id,
                                                    Email.kind == "follow_up")).first()
            sent_before = db.execute(select(Email).where(Email.contact_id == c.id,
                                                         Email.status == "sent")).first()
            if exists or not sent_before:
                continue
            body = (f"Hi {_first(c.name)},\n\nI wanted to follow up on my application for "
                    f"{a.title} at {short_name(a.company)} ({a.applied_on:%b %d}). I'm still very "
                    f"interested and happy to share anything that would help.\n\nThank you,\n{me}")
            db.add(Email(contact_id=c.id, kind="follow_up",
                         subject=f"Following up: {a.title}", body=body))
            n += 1
        a.follow_up_on = date.today() + timedelta(days=days)
    if n:
        log(db, "follow_ups_drafted", f"{n} follow-up drafts")
    db.commit()
    return n


# --- Replies (IMAP) ---------------------------------------------------------------

_REJECT = re.compile(r"(?i)unfortunately|not (be )?moving forward|other candidates|decided not to|"
                     r"not selected|position has been filled|will not be proceeding")
_INTERVIEW = re.compile(r"(?i)interview|schedule (a|some) time|your availability|phone screen|"
                        r"next steps|chat with")


def imap_ready() -> bool:
    return bool(env("IMAP_HOST") and (env("IMAP_USER") or env("SMTP_USER"))
                and (env("IMAP_PASSWORD") or env("SMTP_PASSWORD")))


def check_replies(db: Session, days: int = 14) -> dict:
    if not imap_ready():
        return {"checked": 0, "note": "IMAP not set up"}
    apps = db.execute(select(Application).where(
        Application.status.in_(("applied", "phone_screen", "interview")))).scalars().all()
    contacts = {c.email.lower(): c for c in db.execute(
        select(Contact).where(Contact.email.is_not(None))).scalars()}
    out = {"checked": 0, "matched": 0, "updated": 0}
    m = imaplib.IMAP4_SSL(env("IMAP_HOST"))
    try:
        m.login(env("IMAP_USER") or env("SMTP_USER"), env("IMAP_PASSWORD") or env("SMTP_PASSWORD"))
        m.select("INBOX", readonly=True)
        since = (date.today() - timedelta(days=days)).strftime("%d-%b-%Y")
        _, ids = m.search(None, f'(SINCE "{since}")')
        for mid in ids[0].split()[-400:]:
            _, data = m.fetch(mid, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID)] BODY.PEEK[TEXT]<0.4000>)")
            raw = b"".join(part[1] for part in data if isinstance(part, tuple))
            msg = email.message_from_bytes(raw)
            out["checked"] += 1
            sender = parseaddr(msg.get("From", ""))[1].lower()
            domain = sender.split("@")[-1]
            text = f"{msg.get('Subject', '')}\n{raw.decode('utf-8', 'ignore')}"
            app = None
            for a in apps:
                co = short_name(a.company).lower()
                if (sender in contacts and contacts[sender].company.name == a.company) or \
                        (co.split()[0] in domain) or (co in text.lower() and "application" in text.lower()):
                    app = a
                    break
            if app is None:
                continue
            msg_id = msg.get("Message-ID", "")
            if db.execute(select(Application).where(Application.notes.like(f"%{msg_id}%"))).first():
                continue
            out["matched"] += 1
            new = "rejected" if _REJECT.search(text) else (
                "phone_screen" if _INTERVIEW.search(text) and app.status == "applied" else None)
            if new:
                app.status = new
                out["updated"] += 1
            app.notes = ((app.notes or "") + f"\n[{date.today()}] reply from {sender}: "
                         f"{msg.get('Subject', '')[:120]} {msg_id}").strip()
            log(db, "reply_seen", f"{app.company}: {msg.get('Subject', '')[:120]}",
                job_id=app.job_id, status=new)
        db.commit()
    finally:
        try:
            m.logout()
        except Exception:  # noqa: BLE001
            pass
    return out
