"""Reference data: H-1B sponsors (USCIS), E-Verify employers, known job boards.

  python -m jobagent import-v1          copy them from the archived first version
  python -m jobagent import-uscis FILE  USCIS H-1B Employer Data Hub export (.xlsx/.csv)
  python -m jobagent refresh-everify    re-download the E-Verify list (~8 min)

H-1B numbers are sponsorship HISTORY, never a promise. E-Verify enrollment is
what an employer needs to hire you on STEM OPT.
"""
from __future__ import annotations

import csv
import os
import sqlite3
from collections import defaultdict
from datetime import date, datetime

from sqlalchemy import delete, insert, update

from . import names
from .db import Application, Board, Company, EVerify, Job, SessionLocal, Sponsor, log
from .xlsx_stream import iter_xlsx_rows

_BATCH = 20000


def _core(name: str | None) -> str | None:
    toks = names.core_tokens(name or "")
    return " ".join(toks) if toks else None


def sponsor_score(approvals: int, denials: int, last_year: int | None) -> int:
    """0-100 from approval volume (55) + recency (25) + approval rate (20)."""
    vol = next((v for floor, v in ((500, 55), (100, 48), (25, 38), (5, 26), (1, 14))
                if approvals >= floor), 0)
    ago = date.today().year - last_year if last_year else 99
    rec = 25 if ago <= 1 else 18 if ago <= 2 else 8 if ago <= 4 else 0
    total = approvals + denials
    return min(100, vol + rec + round(20 * approvals / total) if total else vol + rec)


# --- From the archived first version ----------------------------------------------

def import_v1(path: str) -> dict:
    """Sponsors, E-Verify, known boards and your logged applications."""
    src = sqlite3.connect(path)
    db = SessionLocal()
    out = {}
    try:
        db.execute(delete(Sponsor))
        rows = src.execute(
            "select id, name, coalesce(uscis_initial_approvals,0)+coalesce(uscis_continuing_approvals,0),"
            " coalesce(uscis_initial_approvals,0),"
            " coalesce(uscis_initial_denials,0)+coalesce(uscis_continuing_denials,0),"
            " uscis_last_fiscal_year, coalesce(sponsorship_score,0) from companies"
            " where coalesce(sponsorship_score,0)>0 or coalesce(uscis_initial_approvals,0)"
            "+coalesce(uscis_continuing_approvals,0)>0 or coalesce(h1b_filings_total,0)>0").fetchall()
        db.execute(insert(Sponsor), [
            {"id": r[0], "name": r[1], "approvals": r[2], "new_hires": r[3], "denials": r[4],
             "last_year": r[5], "score": r[6]} for r in rows])
        out["sponsors"] = len(rows)

        db.execute(delete(EVerify))
        cur = src.execute("select name, dba, status, workforce from everify_employers")
        n = 0
        while batch := cur.fetchmany(_BATCH):
            db.execute(insert(EVerify), [
                {"name": r[0], "core": _core(r[0]) or (r[0] or "").lower(),
                 "dba_core": _core(r[1]) if r[1] else None, "status": r[2], "workforce": r[3]}
                for r in batch])
            n += len(batch)
        out["everify"] = n

        db.execute(delete(Board))
        boards = src.execute("select company_name, platform, slug, checked_at from ats_boards"
                             " where slug is not null and slug != ''").fetchall()
        db.execute(insert(Board), [
            {"company": r[0], "platform": r[1], "slug": r[2],
             "checked": date.fromisoformat(r[3]) if r[3] else date.today()} for r in boards])
        out["boards"] = len(boards)

        apps = src.execute(
            "select a.status, a.date_applied, a.application_url, a.notes, j.title, j.job_url,"
            " co.name from applications a left join jobs j on j.id = a.job_id"
            " left join companies co on co.id = j.company_id").fetchall()
        added = 0
        for status, applied, app_url, notes, title, job_url, company in apps:
            url = job_url or app_url
            if db.query(Application).filter_by(company=company or "?", title=title or "?").first():
                continue
            db.add(Application(
                company=company or "?", title=title or "?", url=url,
                status={"REJECTED": "rejected", "APPLIED": "applied", "INTERVIEW": "interview",
                        "OFFER": "offer"}.get((status or "").upper(), "applied"),
                applied_on=date.fromisoformat(applied) if applied else date.today(),
                notes=notes))
            added += 1
        out["applications"] = added
        db.commit()
        log(db, "reference_import", f"Imported from v1: {out}")
        db.commit()
    finally:
        src.close()
        db.close()
    return out


# --- USCIS H-1B Employer Data Hub --------------------------------------------------

_APPR = ("new employment approval", "continuation approval", "change with same employer approval",
         "new concurrent approval", "change of employer approval", "amended approval",
         "initial approval", "continuing approval")
_DEN = tuple(a.replace("approval", "denial") for a in _APPR)


def _int(v) -> int:
    try:
        return int(float(str(v).replace(",", "").strip() or 0))
    except ValueError:
        return 0


def import_uscis(paths: list[str]) -> dict:
    agg: dict[str, dict] = defaultdict(lambda: {"name": "", "appr": 0, "new": 0, "den": 0,
                                                "year": None})
    rows_read = 0
    for path in paths:
        if path.lower().endswith((".xlsx", ".xlsm")):
            rows = iter_xlsx_rows(path)
        else:
            rows = csv.reader(open(path, newline="", encoding="utf-8-sig", errors="replace"))
        header = [str(h or "").strip().lower() for h in next(rows, [])]
        col = {h: i for i, h in enumerate(header)}
        emp = next((col[h] for h in ("employer (petitioner) name", "employer", "petitioner")
                    if h in col), None)
        if emp is None:
            raise ValueError(f"{os.path.basename(path)}: no employer column")
        fy = col.get("fiscal year")
        appr = [col[h] for h in _APPR if h in col]
        new = [col[h] for h in ("new employment approval", "initial approval") if h in col]
        den = [col[h] for h in _DEN if h in col]
        for r in rows:
            rows_read += 1
            name = str(r[emp]).strip() if emp < len(r) and r[emp] else ""
            k = names.normalize(name)
            if not k:
                continue
            a = agg[k]
            a["name"] = a["name"] or name.title()
            a["appr"] += sum(_int(r[i]) for i in appr if i < len(r))
            a["new"] += sum(_int(r[i]) for i in new if i < len(r))
            a["den"] += sum(_int(r[i]) for i in den if i < len(r))
            y = _int(r[fy]) if fy is not None and fy < len(r) else 0
            if 1990 <= y <= 2100:
                a["year"] = max(a["year"] or 0, y)
    db = SessionLocal()
    try:
        db.execute(delete(Sponsor))
        db.execute(insert(Sponsor), [
            {"name": a["name"], "approvals": a["appr"], "new_hires": a["new"], "denials": a["den"],
             "last_year": a["year"], "score": sponsor_score(a["appr"], a["den"], a["year"])}
            for a in agg.values() if a["appr"] or a["den"]])
        db.execute(update(Company).values(checked=None))
        log(db, "reference_import", f"USCIS: {rows_read} rows, {len(agg)} employers")
        db.commit()
    finally:
        db.close()
    return {"rows": rows_read, "employers": len(agg)}


# --- E-Verify ---------------------------------------------------------------------
# e-verify.gov's employer search embeds a public USCIS Tableau view. The site
# itself turns away headless browsers, so the view is embedded in a blank local
# page the same way e-verify.gov embeds it, and read through Tableau's API.

_TABLEAU = "https://bigdataanalyticspub-sb.uscis.dhs.gov"
_EMBED = f"""<!doctype html><html><body>
<script type="module" src="{_TABLEAU}/javascripts/api/tableau.embedding.3.latest.min.js"></script>
<tableau-viz src="{_TABLEAU}/views/E-VerifyEmployerSearch_17259895596010/Dashboard"
  toolbar="hidden" width="1200" height="800"></tableau-viz></body></html>"""
_READY = """() => { try { const v = document.querySelector('tableau-viz');
  return !!(v && v.workbook && v.workbook.activeSheet
            && v.workbook.activeSheet.worksheets.length); } catch (e) { return false; } }"""
_SETUP = """async (batch) => {
  const v = document.querySelector('tableau-viz');
  const ws = v.workbook.activeSheet.worksheets.find(w => w.name === 'Employer List');
  await ws.applyRelativeDateFilterAsync('Date Enrolled',
      {periodType: 'years', rangeType: 'last-n', rangeN: 60});
  const r = await ws.getSummaryDataReaderAsync(batch, {ignoreSelection: true});
  window.__ev = r;
  const first = await r.getPageAsync(0);
  return {pages: r.pageCount, cols: first.columns.map(c => c.fieldName)}; }"""
_PAGE = """async (i) => (await window.__ev.getPageAsync(i)).data.map(
    row => row.map(c => c.formattedValue))"""


def refresh_everify(progress=print) -> dict:
    from playwright.sync_api import sync_playwright

    def clean(v):
        v = (v or "").strip()
        return None if not v or v == "Null" else v

    db = SessionLocal()
    rows = 0
    try:
        with sync_playwright() as p:
            browser = None
            for channel in ("chrome", "msedge", None):
                try:
                    browser = p.chromium.launch(channel=channel, headless=True)
                    break
                except Exception:  # noqa: BLE001 - try the next browser
                    continue
            if browser is None:
                raise RuntimeError("No browser available (install Chrome or Edge)")
            page = browser.new_page(viewport={"width": 1300, "height": 900})
            page.set_content(_EMBED, wait_until="domcontentloaded")
            page.wait_for_function(_READY, timeout=180000, polling=1000)
            meta = page.evaluate(_SETUP, 10000)
            col = {n: i for i, n in enumerate(meta["cols"])}
            if any(n not in col for n in ("Employer", "Doing Business As", "Account Status")):
                raise RuntimeError(f"E-Verify columns changed: {meta['cols']}")
            db.execute(delete(EVerify))
            for i in range(meta["pages"]):
                batch = []
                for r in page.evaluate(_PAGE, i):
                    name = clean(r[col["Employer"]])
                    if not name:
                        continue
                    dba = clean(r[col["Doing Business As"]])
                    batch.append({"name": name, "core": _core(name) or name.lower(),
                                  "dba_core": _core(dba) if dba else None,
                                  "status": clean(r[col["Account Status"]]),
                                  "workforce": clean(r[col["Workforce Size"]])
                                  if "Workforce Size" in col else None})
                if batch:
                    db.execute(insert(EVerify), batch)
                rows += len(batch)
                db.commit()
                progress(f"E-Verify page {i + 1}/{meta['pages']}: {rows:,} employers")
            browser.close()
        db.execute(update(Company).values(checked=None))
        log(db, "reference_import", f"E-Verify refreshed: {rows} employers")
        db.commit()
    finally:
        db.close()
    return {"everify": rows, "at": datetime.now().isoformat(timespec="seconds")}


__all__ = ["Job", "import_uscis", "import_v1", "refresh_everify", "sponsor_score"]
