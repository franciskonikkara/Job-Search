"""Command-line entry points used by the daily Claude Code run and the scheduler.

Run from the backend/ folder:
    python -m app.cli prepare            # refresh startups (+E-Verify weekly),
                                         # gather jobs, curate today's list, export
    python -m app.cli gather [--no-jobspy]
    python -m app.cli curate [--rebuild]
    python -m app.cli export [--date YYYY-MM-DD] [--all]
    python -m app.cli ingest [--date YYYY-MM-DD]
    python -m app.cli import-linkedin path/to/Connections.csv
    python -m app.cli import-everify      # E-Verify employers (~8 min, weekly)
    python -m app.cli import-startups     # YC startups that are hiring
"""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime

from sqlalchemy import select

from . import models
from .curation import curate
from .daily import export_day, ingest_day
from .database import SessionLocal, init_db
from .everify import PAGE_URL, import_everify
from .job_sources import gather_all
from .linkedin_import import import_connections
from .startups import import_yc


def _date(s: str | None) -> date:
    return date.fromisoformat(s) if s else date.today()


_EVERIFY_MAX_AGE_DAYS = 7


def _refresh_sources(db) -> None:
    """Daily: YC startup list. Weekly: E-Verify employers (~8 min)."""
    try:
        print(json.dumps({"startups": import_yc(db).__dict__}), flush=True)
    except Exception as exc:  # noqa: BLE001 - a feed hiccup shouldn't stop the run
        print(f"startup import failed: {exc}", flush=True)
    last = db.execute(
        select(models.DolIngest.updated_at)
        .where(models.DolIngest.filename == "E-Verify employers",
               models.DolIngest.status == "done")
        .order_by(models.DolIngest.id.desc()).limit(1)
    ).scalar()
    if last and (datetime.now() - last).days < _EVERIFY_MAX_AGE_DAYS:
        return
    _import_everify_recorded(db)


def _import_everify_recorded(db, progress=None) -> None:
    """E-Verify import, logged as an ingest row (shown on the Data tab)."""
    ing = models.DolIngest(source_url=PAGE_URL, filename="E-Verify employers",
                           status="importing")
    db.add(ing)
    db.commit()
    try:
        r = import_everify(db, progress=progress)
        ing.status, ing.rows_read, ing.companies_upserted = "done", r.rows, r.open_accounts
        ing.message = f"{r.rows:,} E-Verify employers ({r.open_accounts:,} open accounts)"
        print(json.dumps({"everify": r.__dict__}), flush=True)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        ing.status, ing.message = "error", f"E-Verify import failed: {exc}"
        print(ing.message, flush=True)
    db.commit()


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
    sub.add_parser("import-everify", help="refresh E-Verify employers (~8 min)")
    sub.add_parser("import-startups", help="refresh the YC startup list")
    args = ap.parse_args(argv)

    init_db()
    db = SessionLocal()
    try:
        if args.cmd == "prepare":
            _refresh_sources(db)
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
        if args.cmd == "import-everify":
            _import_everify_recorded(db, progress=lambda i, n, rows: print(
                f"page {i}/{n}: {rows} employers", flush=True))
        if args.cmd == "import-startups":
            print(json.dumps(import_yc(db).__dict__))
    finally:
        db.close()


if __name__ == "__main__":
    main()
