"""Step 3 and 5 hand-off: the day's jobs go to Claude, results come back.

  export  writes data/daily/<day>/picks.json: your master resume, and for each
          untailored pick the posting, keyword gaps, contacts found, and the
          path Claude writes its result to (out/<pick_id>.json).
  score   scores a draft resume against the posting (Claude's tailoring loop).
  ingest  reads every out/<pick_id>.json: renders the resume as .docx, checks
          it against the master resume (no invented skills, numbers or
          bullets), computes the fit verdict, stores the drafted answers, and
          turns the drafted emails into drafts waiting for your approval.
Claude runs through Claude Code on your subscription (the daily-jobs skill);
no API key is involved.
"""
from __future__ import annotations

import json
import os
import re
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import DAILY, full_name, load_profile
from .contacts import search_links
from .db import Contact, Email, Pick, log
from .fit_judge import score_fit
from .injection import detect
from .outreach import ensure_drafts
from .resume_checks import check_resume
from .resume_docx import markdown_to_docx
from .resume_match import analyze, implied_skills, missing_jd_words

ATS_TARGET = 80


def day_dir(day: date) -> str:
    return os.path.join(DAILY, day.isoformat())


def _picks(db: Session, day: date) -> list[Pick]:
    return db.execute(select(Pick).where(Pick.day == day).order_by(Pick.rank)).scalars().all()


def export(db: Session, day: date, *, only_new: bool = True, pick_id: int | None = None) -> str:
    """Write the picks file Claude works from. pick_id: just that one job (the
    extension's "Tailor for this job"), tailored again even if it was before."""
    p = load_profile()
    single = db.get(Pick, pick_id) if pick_id else None
    if pick_id and single is None:
        raise ValueError(f"No pick {pick_id}")
    if single:
        day = single.day
    master = p.get("resume_text") or ""
    out_dir = os.path.join(day_dir(day), "out")
    os.makedirs(out_dir, exist_ok=True)
    items = []
    if not single and not _picks(db, day):
        # No list for this day yet (e.g. "Tailor with Claude" before "Find new jobs"):
        # build it from jobs already found. Tailored work from earlier days carries over.
        from .rank import build
        build(db, day)
    for pk in ([single] if single else _picks(db, day)):
        if not single and ((only_new and pk.status != "new") or pk.status in ("skipped", "closed")):
            continue
        if single:
            # Start clean: the chain skips jobs whose files already exist.
            for old in (os.path.join(out_dir, f"{pk.id}.json"),
                        os.path.join(day_dir(day), "work", f"{pk.id}.match.json")):
                if os.path.exists(old):
                    os.remove(old)
        job, co = pk.job, pk.job.company
        jd = f"{job.title}\n{job.description or ''}"
        m = analyze(master, jd)
        pk.injection = detect(job.description)
        contacts = db.execute(select(Contact).where(Contact.company_id == co.id)).scalars().all()
        items.append({
            "pick_id": pk.id, "rank": pk.rank, "bucket": pk.bucket,
            "company": co.name, "startup": co.startup, "title": job.title,
            "location": job.location, "url": job.url, "description": job.description or "",
            "injection_notice": pk.injection, "ats_score_master": m.overall,
            "matched_skills": m.matched_skills, "missing_skills": m.missing_skills,
            "implied_skills": implied_skills(master, m.missing_skills),
            "missing_jd_words": missing_jd_words(master, jd),
            "contacts": [{"contact_id": c.id, "name": c.name, "title": c.title, "role": c.role,
                          "email": c.email, "linkedin_url": c.linkedin_url} for c in contacts],
            "search_links": search_links(co.name, job.title),
            "output_file": os.path.abspath(os.path.join(out_dir, f"{pk.id}.json")),
        })
    db.commit()
    path = os.path.join(day_dir(day), f"single-{single.id}.json" if single else "picks.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"date": day.isoformat(), "ats_target": ATS_TARGET,
                   "candidate": {"name": full_name(p), "background": p.get("background"),
                                 "requires_sponsorship": p.get("requires_sponsorship"),
                                 "linkedin_url": p.get("linkedin_url"),
                                 "resume_text": master},
                   "picks": items}, fh, indent=2, ensure_ascii=False)
    log(db, "exported", f"{len(items)} jobs for tailoring", day=day)
    db.commit()
    return os.path.abspath(path)


def score(db: Session, pick_id: int) -> dict:
    pk = db.get(Pick, pick_id)
    if pk is None:
        raise ValueError(f"pick {pick_id} not found")
    p = load_profile()
    master = p.get("resume_text") or ""
    path = os.path.join(day_dir(pk.day), "out", f"{pk.id}.json")
    resume, scored = master, "master resume (no output file yet)"
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            resume = (json.load(fh).get("resume_markdown") or "").strip() or master
        scored = os.path.abspath(path)
    jd = f"{pk.job.title}\n{pk.job.description or ''}"
    r = analyze(resume, jd)
    return {"pick_id": pk.id, "scored": scored, "target": ATS_TARGET, "score": r.overall,
            "skills_match": r.skills_match, "keyword_coverage": r.keyword_coverage,
            "missing_skills": r.missing_skills,
            "backed_by_your_tools": implied_skills(master, r.missing_skills),
            "missing_jd_words": missing_jd_words(resume, jd, limit=30),
            "checks": check_resume(resume, master, p) if resume is not master else []}


def _safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")[:40]


def _load_json(path: str) -> dict:
    """Read an agent's JSON file, repairing the usual slip (a dropped closing brace)."""
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        for fix in (text.rstrip() + "\n}", text.rstrip() + "\n}\n}", text.rstrip().rstrip(",") + "\n}"):
            try:
                return json.loads(fix)
            except json.JSONDecodeError:
                continue
        raise


def ingest(db: Session, day: date) -> dict:
    p = load_profile()
    master = p.get("resume_text") or ""
    out_dir = os.path.join(day_dir(day), "out")
    res_dir = os.path.join(day_dir(day), "resumes")
    os.makedirs(res_dir, exist_ok=True)
    res = {"updated": 0, "missing": 0, "emails": 0, "errors": []}
    for pk in _picks(db, day):
        path = os.path.join(out_dir, f"{pk.id}.json")
        contacts = db.execute(select(Contact).where(Contact.company_id == pk.job.company_id)).scalars().all()
        match_path = os.path.join(day_dir(day), "work", f"{pk.id}.match.json")
        if not os.path.exists(path) and os.path.exists(match_path):
            # The Job Matcher turned it down and no package was written: record why.
            try:
                m = _load_json(match_path)
                if m.get("decision") == "skip":
                    fit = score_fit(m.get("fit"), pk.job.description or "", injection=bool(pk.injection))
                    fit["label"], fit["summary"] = "Skip", m.get("reason") or fit.get("summary") or ""
                    pk.fit, pk.fit_label = json.dumps(fit), "Skip"
                    res["skipped"] = res.get("skipped", 0) + 1
                    continue
            except Exception as exc:  # noqa: BLE001
                res["errors"].append(f"pick {pk.id} match: {exc}")
        if not os.path.exists(path):
            res["missing"] += pk.status == "new"
            res["emails"] += ensure_drafts(db, pk, contacts)
            continue
        try:
            data = _load_json(path)
            if data.get("skip"):
                # The Job Matcher or AI Twin ruled it out (too senior, clearance, ...).
                job = pk.job
                fit = score_fit(data.get("fit"), job.description or "", injection=bool(pk.injection))
                fit["label"] = "Skip"
                fit["summary"] = data.get("reason") or fit.get("summary") or ""
                pk.fit, pk.fit_label = json.dumps(fit), "Skip"
                res["skipped"] = res.get("skipped", 0) + 1
                continue
            md = (data.get("resume_markdown") or "").strip()
            if not md:
                raise ValueError("resume_markdown is empty")
            job = pk.job
            docx = os.path.join(res_dir, f"{_safe(full_name(p)) or 'Resume'}_Resume_"
                                         f"{_safe(job.company.name)}_{pk.id}.docx")
            markdown_to_docx(md, docx)
            jd = f"{job.title}\n{job.description or ''}"
            pk.resume_md, pk.resume_path = md, os.path.abspath(docx)
            pk.ats_after, pk.ats_before = analyze(md, jd).overall, analyze(master, jd).overall
            checks = check_resume(md, master, p)
            rv = data.get("review") or {}
            if rv:
                # The AI Twin's verdict and what it wants you to look at.
                checks.append({"level": "info", "message": f"AI Twin: {rv.get('verdict', '')}"})
                checks += [{"level": "warning", "message": f"AI Twin: {c}"} for c in rv.get("concerns") or []]
            pk.checks = json.dumps(checks)
            pk.injection = data.get("injection_notice") or pk.injection or detect(job.description)
            fit = score_fit(data.get("fit"), job.description or "", injection=bool(pk.injection))
            pk.fit, pk.fit_label = json.dumps(fit), fit["label"]
            pk.cover_letter = data.get("cover_letter") or None
            if data.get("answers"):
                pk.answers = json.dumps(data["answers"], ensure_ascii=False)
            by_id = {c.id: c for c in contacts}
            for e in data.get("emails") or []:
                c = by_id.get(e.get("contact_id"))
                if not c or not (e.get("body") or "").strip():
                    continue
                old = db.execute(select(Email).where(Email.pick_id == pk.id,
                                                     Email.contact_id == c.id)).scalar_one_or_none()
                if old and old.status != "draft":
                    continue
                other = db.execute(select(Email).where(
                    Email.contact_id == c.id, Email.pick_id != pk.id, Email.kind != "follow_up",
                    Email.status.in_(("draft", "sent")))).first()
                if old is None and other:
                    continue  # already writing to this person about another role
                kind = "intro" if c.email else "linkedin_note"
                body = e["body"].strip() if c.email else e["body"].strip()[:300]
                if old:
                    old.subject, old.body, old.kind = e.get("subject") or old.subject, body, kind
                else:
                    db.add(Email(contact_id=c.id, pick_id=pk.id, kind=kind, body=body,
                                 subject=e.get("subject") or f"{job.title} application"))
                    res["emails"] += 1
            res["emails"] += ensure_drafts(db, pk, contacts)
            if pk.status == "new":
                pk.status = "tailored"
            res["updated"] += 1
        except Exception as exc:  # noqa: BLE001 - report and continue
            res["errors"].append(f"pick {pk.id}: {exc}")
    log(db, "ingested", f"{res['updated']} tailored, {res['emails']} email drafts", day=day,
        errors=res["errors"] or None)
    db.commit()
    return res
