"""Command-line entry points used by the daily Claude Code run and the scheduler.

Run from the backend/ folder:
    python -m app.cli prepare            # gather jobs, curate today's list, export
    python -m app.cli gather [--no-jobspy]
    python -m app.cli curate [--rebuild]
    python -m app.cli export [--date YYYY-MM-DD] [--all]
    python -m app.cli ingest [--date YYYY-MM-DD]
    python -m app.cli import-linkedin path/to/Connections.csv
"""
from __future__ import annotations

import argparse
import json
from datetime import date

from .curation import curate
from .daily import export_day, ingest_day
from .database import SessionLocal, init_db
from .job_sources import gather_all
from .linkedin_import import import_connections


def _date(s: str | None) -> date:
    return date.fromisoformat(s) if s else date.today()


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m app.cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--no-jobspy", action="store_true")
    p.add_argument("--rebuild", action="store_true")
    p = sub.add_parser("gather")
    p.add_argument("--no-jobspy", action="store_true")
    p = sub.add_parser("curate")
    p.add_argument("--rebuild", action="store_true")
    p = sub.add_parser("export")
    p.add_argument("--date")
    p.add_argument("--all", action="store_true", help="include already-tailored picks")
    p = sub.add_parser("ingest")
    p.add_argument("--date")
    p = sub.add_parser("import-linkedin")
    p.add_argument("path")
    args = ap.parse_args(argv)

    init_db()
    db = SessionLocal()
    try:
        if args.cmd in ("prepare", "gather"):
            r = gather_all(db, use_jobspy=not args.no_jobspy)
            print(json.dumps({
                "companies_queried": r.companies_queried, "jobs_seen": r.jobs_seen,
                "cyber_matched": r.cyber_matched, "inserted": r.inserted,
                "duplicates": r.duplicates, "errors": len(r.errors),
            }))
        if args.cmd in ("prepare", "curate"):
            picks = curate(db, rebuild=args.rebuild)
            print(f"{len(picks)} picks for {date.today().isoformat()}")
        if args.cmd == "prepare":
            print(export_day(db, date.today()))
        if args.cmd == "export":
            print(export_day(db, _date(args.date), only_untailored=not args.all))
        if args.cmd == "ingest":
            r = ingest_day(db, _date(args.date))
            print(json.dumps({"updated": r.updated, "missing": r.missing,
                              "errors": r.errors}))
        if args.cmd == "import-linkedin":
            with open(args.path, "rb") as fh:
                r = import_connections(db, fh.read())
            print(json.dumps(r.__dict__))
    finally:
        db.close()


if __name__ == "__main__":
    main()
