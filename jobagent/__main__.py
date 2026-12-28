"""Command line. Run from the project folder:

  .venv\\Scripts\\python -m jobagent serve            dashboard at http://127.0.0.1:8000
  .venv\\Scripts\\python -m jobagent prepare          find -> rank -> contacts -> export for Claude
  .venv\\Scripts\\python -m jobagent finish           ingest Claude's work -> follow-ups -> replies -> Excel
  (scripts\\run_daily.ps1 runs prepare, Claude, then finish.)

  find | rank [--no-links] | contacts | export | ingest [--date D] | score PICK_ID
  excel | autofill PICK_ID | follow-ups | replies
  import-v1 PATH_TO_OLD_DB | import-uscis FILE... | refresh-everify
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date

from sqlalchemy import select

from .db import Pick, SessionLocal, init_db


def _day(s: str | None) -> date:
    return date.fromisoformat(s) if s else date.today()


def find_contacts(db, day: date) -> dict:
    from . import contacts
    picks = db.execute(select(Pick).where(Pick.day == day, Pick.status.in_(("new", "tailored")))
                       ).scalars().all()
    seen, total = set(), 0
    if not contacts.providers():
        return {"companies": 0, "contacts": 0,
                "note": "No contact API keys in .env: search links only"}
    for pk in picks:
        c = pk.job.company
        if c.id in seen:
            continue
        seen.add(c.id)
        total += len(contacts.find_for(db, c))
    return {"companies": len(seen), "contacts": total}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m jobagent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=8000)
    sub.add_parser("prepare")
    s = sub.add_parser("finish")
    s.add_argument("--date")
    sub.add_parser("find")
    s = sub.add_parser("rank")
    s.add_argument("--no-links", action="store_true")
    sub.add_parser("contacts")
    s = sub.add_parser("export")
    s.add_argument("--all", action="store_true")
    s.add_argument("--pick", type=int, help="just this pick (tailor it again)")
    s = sub.add_parser("ingest")
    s.add_argument("--date")
    s = sub.add_parser("score")
    s.add_argument("pick_id", type=int)
    sub.add_parser("excel")
    s = sub.add_parser("autofill")
    s.add_argument("pick_id", type=int)
    sub.add_parser("follow-ups")
    sub.add_parser("replies")
    s = sub.add_parser("import-v1")
    s.add_argument("path")
    s = sub.add_parser("import-uscis")
    s.add_argument("files", nargs="+")
    sub.add_parser("refresh-everify")
    a = ap.parse_args(argv)

    init_db()
    if a.cmd == "serve":
        import uvicorn
        uvicorn.run("jobagent.web:app", host="127.0.0.1", port=a.port)
        return
    if a.cmd == "autofill":
        from .autofill import run
        run(a.pick_id)
        return
    if a.cmd == "import-v1":
        from .reference import import_v1
        print(import_v1(a.path))
        return
    if a.cmd == "import-uscis":
        from .reference import import_uscis
        print(import_uscis(a.files))
        return
    if a.cmd == "refresh-everify":
        from .reference import refresh_everify
        print(refresh_everify())
        return

    db = SessionLocal()
    out: dict = {}
    try:
        if a.cmd in ("prepare", "find"):
            from .find import run
            r = run()
            out["find"] = {"new_jobs": r.added, "cyber_seen": r.cyber, "seen": r.seen,
                           "descriptions_filled": r.filled, "errors": len(r.errors),
                           "by_source": r.by_source}
        if a.cmd in ("prepare", "rank"):
            from .rank import build
            out["list"] = build(db, check_links=not getattr(a, "no_links", False))
        if a.cmd in ("prepare", "contacts"):
            out["contacts"] = find_contacts(db, date.today())
        if a.cmd in ("prepare", "export"):
            from .tailor import export
            out["picks_file"] = export(db, date.today(), only_new=not getattr(a, "all", False),
                                       pick_id=getattr(a, "pick", None))
        if a.cmd in ("finish", "ingest"):
            from .tailor import ingest
            out["ingest"] = ingest(db, _day(getattr(a, "date", None)))
        if a.cmd in ("finish", "follow-ups"):
            from .outreach import follow_up_drafts
            out["follow_ups"] = follow_up_drafts(db)
        if a.cmd in ("finish", "replies"):
            from .outreach import check_replies
            out["replies"] = check_replies(db)
        if a.cmd == "score":
            from .tailor import score
            out = score(db, a.pick_id)
        if a.cmd in ("prepare", "finish", "excel"):
            from .excel import export as xl
            out["excel"] = xl()
    finally:
        db.close()
    json.dump(out, sys.stdout, indent=2, default=str)
    print()


if __name__ == "__main__":
    main()
