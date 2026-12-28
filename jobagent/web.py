"""Dashboard API + static frontend (web/). Local only: http://127.0.0.1:8000"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import threading
from datetime import date, datetime, timedelta

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import func, select

from . import contacts as contacts_mod
from . import master
from .config import DAILY, ROOT, load_profile, save_profile
from .db import Application, Company, Contact, Email, Event, Job, Pick, SessionLocal, init_db, log
from .injection import detect
from .outreach import imap_ready, mark_sent, send, smtp_ready
from .resume_match import analyze
from .sources import http

init_db()
app = FastAPI(title="Job Agent")
_WEB = os.path.join(ROOT, "web")
# A hidden window, not DETACHED_PROCESS: PowerShell exits at once without a console.
_DETACHED = (subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
             if sys.platform == "win32" else 0)
_RUNS: dict[str, dict] = {}


@app.middleware("http")
async def _no_cache(request: Request, call_next):
    resp = await call_next(request)
    if not request.url.path.startswith("/api"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


def _db():
    return SessionLocal()


# --- Serialization ------------------------------------------------------------------

def _email(e: Email) -> dict:
    return {"id": e.id, "kind": e.kind, "subject": e.subject, "body": e.body, "status": e.status,
            "sent_at": e.sent_at, "error": e.error, "pick_id": e.pick_id,
            "contact": _contact(e.contact)}


def _contact(c: Contact) -> dict:
    return {"id": c.id, "name": c.name, "title": c.title, "role": c.role, "email": c.email,
            "confidence": c.email_confidence, "linkedin_url": c.linkedin_url, "source": c.source,
            "company": c.company.name}


def _company(c: Company) -> dict:
    return {"id": c.id, "name": c.name, "startup": c.startup, "h1b_score": c.h1b_score,
            "h1b_approvals": c.h1b_approvals, "everify": c.everify, "website": c.website}


def _apply_url(url: str) -> str:
    """The application form itself, where the job board has a separate page for it."""
    u = url.rstrip("/")
    if "jobs.lever.co" in u and not u.endswith("/apply"):
        return u + "/apply"
    if "jobs.ashbyhq.com" in u and "/application" not in u:
        return u + "/application"
    return url


def _pick(db, k: Pick, full: bool = False) -> dict:
    j = k.job
    out = {"id": k.id, "rank": k.rank, "bucket": k.bucket, "score": k.score, "status": k.status,
           "reasons": k.reasons, "ats_before": k.ats_before, "ats_after": k.ats_after,
           "fit_label": k.fit_label, "has_resume": bool(k.resume_path and os.path.exists(k.resume_path)),
           "injection": k.injection, "checks": json.loads(k.checks or "[]"),
           "job": {"id": j.id, "title": j.title, "location": j.location, "url": j.url,
                   "apply_url": _apply_url(j.url),
                   "source": j.source, "posted": j.posted, "link_status": j.link_status,
                   "has_description": bool(j.description and len(j.description) > 300)},
           "company": _company(j.company)}
    if full:
        out["job"]["description"] = j.description
        out.update(resume_md=k.resume_md, cover_letter=k.cover_letter,
                   answers=json.loads(k.answers or "{}"), fit=json.loads(k.fit or "null"),
                   contacts=[_contact(c) for c in db.execute(
                       select(Contact).where(Contact.company_id == j.company_id)).scalars()],
                   emails=[_email(e) for e in db.execute(
                       select(Email).where(Email.pick_id == k.id)).scalars()],
                   search_links=contacts_mod.search_links(j.company.name, j.title))
    return out


# --- Today --------------------------------------------------------------------------

@app.get("/api/today")
def today(day: str | None = None):
    db = _db()
    try:
        d = date.fromisoformat(day) if day else (
            db.execute(select(Pick.day).order_by(Pick.day.desc())).scalars().first() or date.today())
        picks = db.execute(select(Pick).where(Pick.day == d).order_by(Pick.rank)).scalars().all()
        note = {}
        p = os.path.join(DAILY, d.isoformat(), "list.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as fh:
                note = json.load(fh)
        prof = load_profile()
        days = [x for (x,) in db.execute(select(Pick.day).distinct().order_by(Pick.day.desc()).limit(14))]
        return {"day": d, "days": days, "picks": [_pick(db, k) for k in picks],
                "target": int(prof.get("daily_count") or 50),
                "startup_share": float(prof.get("startup_share") or 0.2), "note": note.get("note", "")}
    finally:
        db.close()


@app.get("/api/picks/{pick_id}")
def pick_detail(pick_id: int):
    db = _db()
    try:
        k = db.get(Pick, pick_id)
        if not k:
            raise HTTPException(404, "Not found")
        return _pick(db, k, full=True)
    finally:
        db.close()


class StatusIn(BaseModel):
    status: str
    note: str | None = None


@app.post("/api/picks/{pick_id}/status")
def set_status(pick_id: int, body: StatusIn):
    if body.status not in ("new", "tailored", "applied", "skipped"):
        raise HTTPException(400, "Unknown status")
    db = _db()
    try:
        k = db.get(Pick, pick_id)
        if not k:
            raise HTTPException(404, "Not found")
        k.status = body.status
        j = k.job
        if body.status == "applied":
            a = db.execute(select(Application).where(Application.job_id == j.id)).scalar_one_or_none()
            if a is None:
                days = int(load_profile().get("follow_up_days") or 10)
                db.add(Application(job_id=j.id, company=j.company.name, title=j.title, url=j.url,
                                   resume_path=k.resume_path,
                                   follow_up_on=date.today() + timedelta(days=days),
                                   notes=f"From the {k.day} list (#{k.rank}, {k.bucket})"
                                   + (f". {body.note}" if body.note else "")))
        log(db, f"pick_{body.status}", f"{j.title} at {j.company.name}", job_id=j.id)
        db.commit()
        return _pick(db, k)
    finally:
        db.close()


class DescIn(BaseModel):
    description: str


@app.put("/api/picks/{pick_id}/description")
def set_description(pick_id: int, body: DescIn):
    text = body.description.strip()
    if len(text) < 100:
        raise HTTPException(400, "Paste the whole job description")
    db = _db()
    try:
        k = db.get(Pick, pick_id)
        k.job.description = text
        k.injection = detect(text)
        k.ats_before = analyze(load_profile().get("resume_text") or "", f"{k.job.title}\n{text}").overall
        db.commit()
        return _pick(db, k, full=True)
    finally:
        db.close()


@app.get("/api/picks/{pick_id}/resume")
def resume_file(pick_id: int):
    db = _db()
    try:
        k = db.get(Pick, pick_id)
        if not k or not k.resume_path or not os.path.exists(k.resume_path):
            raise HTTPException(404, "No tailored resume yet")
        return FileResponse(k.resume_path, filename=os.path.basename(k.resume_path))
    finally:
        db.close()


@app.post("/api/picks/{pick_id}/autofill", status_code=202)
def autofill(pick_id: int):
    subprocess.Popen([sys.executable, "-m", "jobagent", "autofill", str(pick_id)], cwd=ROOT,
                     creationflags=_DETACHED, close_fds=True)
    return {"started": True}


# --- Runs (background steps) --------------------------------------------------------

def _bg(name: str, fn) -> None:
    def go():
        _RUNS[name] = {"status": "running", "started": datetime.now().isoformat(timespec="seconds")}
        try:
            _RUNS[name].update(status="done", result=fn())
        except Exception as exc:  # noqa: BLE001
            _RUNS[name].update(status="error", result=str(exc))
    if _RUNS.get(name, {}).get("status") == "running":
        raise HTTPException(409, f"{name} is already running")
    threading.Thread(target=go, daemon=True).start()


@app.post("/api/run/{step}", status_code=202)
def run_step(step: str):
    from .__main__ import find_contacts

    def find():
        from .find import run
        from .rank import build
        r = run()
        db = _db()
        try:
            return {"new_jobs": r.added, "list": build(db)}
        finally:
            db.close()

    def rank():
        from .rank import build
        db = _db()
        try:
            return build(db)
        finally:
            db.close()

    def people():
        db = _db()
        try:
            return find_contacts(db, date.today())
        finally:
            db.close()

    def finish():
        from .excel import export as xl
        from .outreach import check_replies, follow_up_drafts
        from .tailor import ingest
        db = _db()
        try:
            return {"ingest": ingest(db, date.today()), "follow_ups": follow_up_drafts(db),
                    "replies": check_replies(db), "excel": xl()}
        finally:
            db.close()

    if step == "tailor":
        script = os.path.join(ROOT, "scripts", "run_daily.ps1")
        subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script, "-SkipFind"],
                         cwd=ROOT, creationflags=_DETACHED, close_fds=True)
        _RUNS["tailor"] = {"status": "started", "started": datetime.now().isoformat(timespec="seconds"),
                           "result": "Claude is tailoring in the background; see data/logs."}
        return _RUNS["tailor"]
    fns = {"find": find, "rank": rank, "contacts": people, "finish": finish}
    if step not in fns:
        raise HTTPException(404, "Unknown step")
    _bg(step, fns[step])
    return {"started": step}


@app.get("/api/runs")
def runs():
    out = dict(_RUNS)
    status = os.path.join(ROOT, "data", "logs", "tailor-status.json")
    if "tailor" in out and os.path.exists(status):
        try:
            with open(status, encoding="utf-8-sig") as f:
                st = json.load(f)
            if st.get("at", "") >= out["tailor"].get("started", ""):
                out["tailor"] = {**out["tailor"], "status": st.get("status"), "result": st.get("message")}
        except (OSError, ValueError):
            pass
    return out


# --- Emails / contacts ---------------------------------------------------------------

@app.get("/api/emails")
def emails(status: str = Query("draft")):
    db = _db()
    try:
        q = select(Email).order_by(Email.created.desc())
        if status != "all":
            q = q.where(Email.status == status)
        out = []
        for e in db.execute(q.limit(500)).scalars():
            d = _email(e)
            if e.pick:
                d["job"] = {"title": e.pick.job.title, "rank": e.pick.rank, "day": e.pick.day}
            out.append(d)
        return out
    finally:
        db.close()


class EmailIn(BaseModel):
    subject: str
    body: str


@app.put("/api/emails/{email_id}")
def edit_email(email_id: int, body: EmailIn):
    db = _db()
    try:
        e = db.get(Email, email_id)
        if not e or e.status != "draft":
            raise HTTPException(400, "Only drafts can be edited")
        e.subject, e.body = body.subject, body.body
        db.commit()
        return _email(e)
    finally:
        db.close()


@app.post("/api/emails/{email_id}/send")
def send_email(email_id: int):
    db = _db()
    try:
        try:
            return _email(send(db, email_id))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, f"Sending failed: {exc}") from exc
    finally:
        db.close()


@app.post("/api/emails/{email_id}/{action}")
def email_action(email_id: int, action: str):
    db = _db()
    try:
        e = db.get(Email, email_id)
        if not e:
            raise HTTPException(404, "Not found")
        if action == "mark-sent":
            mark_sent(db, e, "your mail app" if e.kind != "linkedin_note" else "LinkedIn")
        elif action == "skip":
            e.status = "skipped"
            db.commit()
        elif action == "restore":
            e.status = "draft"
            db.commit()
        else:
            raise HTTPException(404, "Unknown action")
        return _email(e)
    finally:
        db.close()


@app.post("/api/companies/{company_id}/contacts")
def company_contacts(company_id: int, refresh: bool = False):
    db = _db()
    try:
        c = db.get(Company, company_id)
        if not contacts_mod.providers():
            raise HTTPException(400, "Add HUNTER_API_KEY, APOLLO_API_KEY or BRAVE_API_KEY to .env, "
                                     "or add a person by hand")
        return [_contact(x) for x in contacts_mod.find_for(db, c, refresh=refresh)]
    finally:
        db.close()


class ContactIn(BaseModel):
    company_id: int
    name: str
    title: str | None = None
    role: str = "team"
    email: str | None = None
    linkedin_url: str | None = None
    pick_id: int | None = None


@app.post("/api/contacts")
def add_contact(body: ContactIn):
    """Someone you found yourself (e.g. on LinkedIn). Gets a draft for the pick."""
    from .outreach import ensure_drafts
    db = _db()
    try:
        c = Contact(company_id=body.company_id, name=body.name.strip(), title=body.title,
                    role=body.role if body.role in ("recruiter", "hiring_manager", "team") else "team",
                    email=(body.email or "").strip() or None,
                    linkedin_url=(body.linkedin_url or "").strip() or None, source="manual")
        db.add(c)
        db.flush()
        if body.pick_id:
            ensure_drafts(db, db.get(Pick, body.pick_id), [c])
        log(db, "contact_added", f"{c.name} ({c.title or c.role})")
        db.commit()
        return _contact(c)
    finally:
        db.close()


# --- Applications ---------------------------------------------------------------------

@app.get("/api/applications")
def applications():
    db = _db()
    try:
        return [{"id": a.id, "company": a.company, "title": a.title, "url": a.url,
                 "status": a.status, "applied_on": a.applied_on, "follow_up_on": a.follow_up_on,
                 "notes": a.notes, "has_resume": bool(a.resume_path and os.path.exists(a.resume_path))}
                for a in db.execute(select(Application).order_by(Application.applied_on.desc())).scalars()]
    finally:
        db.close()


class AppIn(BaseModel):
    status: str | None = None
    notes: str | None = None


@app.put("/api/applications/{app_id}")
def edit_application(app_id: int, body: AppIn):
    db = _db()
    try:
        a = db.get(Application, app_id)
        if body.status:
            if body.status not in ("applied", "phone_screen", "interview", "offer", "rejected",
                                   "withdrawn", "ghosted"):
                raise HTTPException(400, "Unknown status")
            if body.status != a.status:
                log(db, "application_status", f"{a.company}: {a.status} -> {body.status}",
                    job_id=a.job_id)
            a.status = body.status
        if body.notes is not None:
            a.notes = body.notes
        db.commit()
        return {"ok": True}
    finally:
        db.close()


# --- Save-job button ------------------------------------------------------------------

class CaptureIn(BaseModel):
    url: str
    title: str
    company: str
    location: str | None = None
    description: str | None = None
    apply_url: str | None = None


def _warnings(job: Job) -> list[str]:
    """Why this job may not be worth applying to (the daily list's own filters)."""
    from .roles import (government_work, is_defense_employer, requires_clearance,
                        says_no_sponsorship)
    w, desc, c = [], job.description or "", job.company
    if is_defense_employer(c.name):
        w.append("Defense / military / intelligence employer")
    if requires_clearance(desc, job.title):
        w.append("Asks for a security clearance")
    if says_no_sponsorship(desc):
        w.append("Says no visa sponsorship or citizens only")
    g = government_work(job.title, desc)
    if g:
        w.append(f"Government work (\"{g}\")")
    return w


@app.post("/api/capture")
def capture(body: CaptureIn):
    """A job you saved from LinkedIn / Jobright / any page with the bookmarklet.
    Nothing is fetched from that site: the bookmark sends what your browser shows."""
    from . import names
    from .rank import add_saved
    from .roles import categorize
    if not (body.title.strip() and body.company.strip() and body.url.startswith("http")):
        raise HTTPException(400, "Title, company and link are needed")
    db = _db()
    try:
        url = body.url.strip()[:1024]
        job = db.execute(select(Job).where(Job.url == url)).scalar_one_or_none()
        if job is None:
            # Same posting found earlier under another link (tracking parameters,
            # the employer's own site): reuse it instead of adding a duplicate.
            keys = _job_keys(url)
            c = names.company(db, body.company.strip())
            title = names.normalize(body.title)
            for j in db.scalars(select(Job).where(Job.company_id == c.id)):
                if _job_keys(j.url) & keys or names.normalize(j.title) == title:
                    job = j
                    break
        if job is None:
            job = Job(company_id=c.id, title=body.title.strip()[:255], url=url,
                      location=body.location or None, category=categorize(body.title),
                      source="saved")
            db.add(job)
        desc = (body.description or "").strip()
        if len(desc) > len(job.description or ""):
            job.description = desc
        job.source, job.first_seen = "saved", date.today()
        db.flush()
        k = add_saved(db, job)
        k.injection = detect(job.description)
        db.commit()
        c = job.company
        return {"rank": k.rank, "id": k.id, "company": c.name, "title": job.title,
                "h1b_score": c.h1b_score, "h1b_approvals": c.h1b_approvals, "everify": c.everify,
                "startup": c.startup, "warnings": _warnings(job), "status": k.status}
    finally:
        db.close()


# --- Activity / settings / export -----------------------------------------------------

@app.get("/api/activity")
def activity(limit: int = 200):
    db = _db()
    try:
        return [{"at": e.at, "kind": e.kind, "detail": e.detail} for e in db.execute(
            select(Event).order_by(Event.at.desc()).limit(limit)).scalars()]
    finally:
        db.close()


@app.get("/api/status")
def status():
    db = _db()
    try:
        counts = {
            "jobs": db.scalar(select(func.count()).select_from(Job)),
            "applications": db.scalar(select(func.count()).select_from(Application)),
            "drafts": db.scalar(select(func.count()).where(Email.status == "draft")),
            "contacts": db.scalar(select(func.count()).select_from(Contact)),
        }
    finally:
        db.close()
    return {"health": http.health(), "counts": counts, "smtp": smtp_ready(), "imap": imap_ready(),
            "contact_providers": [n for n, _, _ in contacts_mod.providers()]}


# --- Browser extension --------------------------------------------------------------

def _job_keys(url: str) -> set[str]:
    """Ways one posting's URL can look: the job page, its /apply page, an
    embedded Greenhouse form (?gh_jid=123), with or without query strings."""
    from urllib.parse import parse_qs, urlparse
    u = urlparse(url.strip())
    keys = set()
    path = re.sub(r"/(apply|application)/?$", "", u.path.rstrip("/"))
    keys.add(f"{u.netloc.lower().removeprefix('www.')}{path}".lower())
    q = parse_qs(u.query)
    for name in ("gh_jid", "jobId", "job_id", "jid"):
        for v in q.get(name, []):
            if v.isdigit():
                keys.add(f"id:{v}")
    m = re.search(r"/jobs?/(\d{5,})", u.path)
    if m:
        keys.add(f"id:{m.group(1)}")
    return keys


@app.post("/api/picks/{pick_id}/tailor", status_code=202)
def tailor_one(pick_id: int):
    """Tailor one job now (the extension's "Tailor for this job")."""
    db = _db()
    try:
        if not db.get(Pick, pick_id):
            raise HTTPException(404, "Not found")
    finally:
        db.close()
    status = os.path.join(ROOT, "data", "logs", f"tailor-{pick_id}.json")
    if os.path.exists(status):
        try:
            with open(status, encoding="utf-8-sig") as f:
                st = json.load(f)
            age = (datetime.now() - datetime.fromisoformat(st.get("at", "2000-01-01T00:00:00"))).total_seconds()
            if st.get("status") == "running" and age < 1800:
                return st
        except (OSError, ValueError):
            pass
    os.makedirs(os.path.dirname(status), exist_ok=True)
    st = {"status": "running", "message": "Starting Claude…", "at": datetime.now().isoformat(timespec="seconds")}
    with open(status, "w", encoding="utf-8") as f:
        json.dump(st, f)
    script = os.path.join(ROOT, "scripts", "tailor_one.ps1")
    subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script, "-PickId", str(pick_id)],
                     cwd=ROOT, creationflags=_DETACHED, close_fds=True)
    return st


@app.get("/api/picks/{pick_id}/tailor")
def tailor_one_status(pick_id: int):
    status = os.path.join(ROOT, "data", "logs", f"tailor-{pick_id}.json")
    if not os.path.exists(status):
        return {"status": "none"}
    with open(status, encoding="utf-8-sig") as f:
        return json.load(f)


@app.get("/api/master-resume")
def get_master_resume():
    p = master.path()
    if not p:
        raise HTTPException(404, "No resume yet. Upload one in Settings.")
    return FileResponse(p, filename=master.display_name(p))


@app.get("/api/master-resume/info")
def master_resume_info():
    up = master.uploaded()
    return {"uploaded": bool(up), "name": master.display_name(up) if up else None}


@app.post("/api/master-resume")
async def upload_master_resume(request: Request, name: str):
    try:
        p = master.save(name, await request.body())
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"uploaded": True, "name": os.path.basename(p)}


@app.get("/api/extension/master")
def extension_master():
    """Your master resume for the extension, for jobs with no tailored resume."""
    p = master.path()
    if not p:
        raise HTTPException(404, "No resume yet.")
    with open(p, "rb") as f:
        return {"name": master.display_name(p), "type": master.TYPES[os.path.splitext(p)[1].lower()],
                "b64": base64.b64encode(f.read()).decode()}


@app.get("/api/extension/match")
def extension_match(url: str = "", pick_id: int | None = None):
    """Today's (or a recent) pick for the page the extension is on, with the
    tailored resume, cover letter and drafted answers. 404 if none.
    pick_id: a job saved from Jobright / LinkedIn whose application opened in this tab."""
    want = _job_keys(url) if url else set()
    db = _db()
    try:
        if pick_id:
            picks = [k for k in [db.get(Pick, pick_id)] if k]
        else:
            picks = db.scalars(select(Pick).order_by(Pick.day.desc(), Pick.rank).limit(600)).all()
        for k in picks:
            if not pick_id and not (_job_keys(k.job.url) & want):
                continue
            c = k.job.company
            out = {"pick_id": k.id, "company": c.name, "title": k.job.title,
                   "ats_after": k.ats_after, "ats_before": k.ats_before, "fit_label": k.fit_label,
                   "status": k.status, "warnings": _warnings(k.job), "h1b_score": c.h1b_score,
                   "everify": c.everify, "startup": c.startup, "cover_letter": k.cover_letter or "",
                   "answers": json.loads(k.answers or "{}"), "resume": None}
            if k.resume_path and os.path.exists(k.resume_path):
                with open(k.resume_path, "rb") as f:
                    out["resume"] = {"name": os.path.basename(k.resume_path),
                                     "type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                                     "b64": base64.b64encode(f.read()).decode()}
            return out
    finally:
        db.close()
    raise HTTPException(404, "This page isn't one of your Job Desk picks.")


@app.get("/api/profile")
def get_profile():
    from .config import ROLE_FAMILIES
    return {**load_profile(), "_families": {k: v["label"] for k, v in ROLE_FAMILIES.items()}}


@app.put("/api/profile")
def put_profile(body: dict):
    body.pop("_families", None)
    return save_profile(body)


@app.get("/api/excel")
def excel():
    from .excel import export as xl
    path = xl()
    return FileResponse(path, filename="job-log.xlsx")


@app.get("/", include_in_schema=False)
def index():
    with open(os.path.join(_WEB, "index.html"), encoding="utf-8") as fh:
        html = fh.read()
    for name in ("app.js", "styles.css"):
        v = int(os.path.getmtime(os.path.join(_WEB, name)))
        html = html.replace(f'"/{name}"', f'"/{name}?v={v}"')
    return HTMLResponse(html)


app.mount("/", StaticFiles(directory=_WEB, html=True), name="web")
