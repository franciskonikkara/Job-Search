"""E-Verify employers: import from the official search tool, and look up by name.

Why it matters: an employer must be enrolled in E-Verify to hire someone on
the STEM OPT extension, so an "Open" E-Verify account marks a company as a
realistic OPT / STEM OPT employer even when it has no H-1B history.

Source: the E-Verify Employer Search on e-verify.gov is an embedded public
USCIS Tableau dashboard with no bulk download. import_everify() embeds that
dashboard in headless Edge and reads its "Employer List" sheet through
Tableau's own embedding API, 10,000 rows at a time (~1.27M employers, about
8 minutes).
USCIS updates it daily; refreshing weekly is plenty.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import delete, insert, or_, select
from sqlalchemy.orm import Session

from . import models
from .company_match import core_tokens, match_keys
from .utils import normalize_name

PAGE_URL = "https://www.e-verify.gov/e-verify-employer-search"
# The search page embeds this public USCIS Tableau view. e-verify.gov itself
# turns away headless browsers, so the view is embedded in a blank local page
# the same way e-verify.gov embeds it.
_TABLEAU = "https://bigdataanalyticspub-sb.uscis.dhs.gov"
_EMBED_HTML = f"""<!doctype html><html><body>
<script type="module" src="{_TABLEAU}/javascripts/api/tableau.embedding.3.latest.min.js"></script>
<tableau-viz src="{_TABLEAU}/views/E-VerifyEmployerSearch_17259895596010/Dashboard"
  toolbar="hidden" width="1200" height="800"></tableau-viz>
</body></html>"""
_BATCH = 10000
_RECHECK_DAYS = 30

# Runs in the e-verify.gov page. The dashboard defaults to employers enrolled
# this year, so the enrollment-date filter is widened to the last 60 years.
_SETUP_JS = """
async (batch) => {
  const v = document.querySelector('tableau-viz');
  const ws = v.workbook.activeSheet.worksheets.find(w => w.name === 'Employer List');
  await ws.applyRelativeDateFilterAsync('Date Enrolled',
      {periodType: 'years', rangeType: 'last-n', rangeN: 60});
  const r = await ws.getSummaryDataReaderAsync(batch, {ignoreSelection: true});
  window.__ev = r;
  const first = await r.getPageAsync(0);
  return {total: r.totalRowCount, pages: r.pageCount,
          cols: first.columns.map(c => c.fieldName)};
}
"""
_PAGE_JS = """
async (i) => (await window.__ev.getPageAsync(i)).data.map(
    row => row.map(c => c.formattedValue))
"""
_READY_JS = """
() => { try {
  const v = document.querySelector('tableau-viz');
  return !!(v && v.workbook && v.workbook.activeSheet
            && v.workbook.activeSheet.worksheets.length);
} catch (e) { return false; } }
"""


def _core(name: str | None) -> str | None:
    toks = core_tokens(name or "")
    return " ".join(toks) if toks else None


def _clean(v: str | None) -> str | None:
    v = (v or "").strip()
    return None if not v or v == "Null" else v


@dataclass
class EVerifyImportResult:
    rows: int = 0
    open_accounts: int = 0


def import_everify(db: Session, progress=None) -> EVerifyImportResult:
    """Replace the everify_employers table with a fresh export."""
    from playwright.sync_api import sync_playwright

    result = EVerifyImportResult()
    with sync_playwright() as p:
        browser = None
        for channel in ("msedge", "chrome", None):
            try:
                browser = p.chromium.launch(channel=channel, headless=True)
                break
            except Exception:  # noqa: BLE001 - try the next browser
                continue
        if browser is None:
            raise RuntimeError("No browser available (install Edge or Chrome)")
        page = browser.new_page(viewport={"width": 1300, "height": 900})
        page.set_content(_EMBED_HTML, wait_until="domcontentloaded")
        page.wait_for_function(_READY_JS, timeout=180000, polling=1000)
        meta = page.evaluate(_SETUP_JS, _BATCH)
        col = {name: i for i, name in enumerate(meta["cols"])}
        need = ("Employer", "Doing Business As", "Account Status")
        if any(n not in col for n in need):
            raise RuntimeError(f"E-Verify columns changed: {meta['cols']}")

        db.execute(delete(models.EVerifyEmployer))
        for i in range(meta["pages"]):
            rows = page.evaluate(_PAGE_JS, i)
            batch = []
            for r in rows:
                name = _clean(r[col["Employer"]])
                if not name:
                    continue
                dba = _clean(r[col["Doing Business As"]])
                status = _clean(r[col["Account Status"]])
                batch.append({
                    "name": name[:512], "dba": dba[:512] if dba else None,
                    "core": (_core(name) or name.lower())[:512],
                    "dba_core": (_core(dba) or None) if dba else None,
                    "status": status,
                    "enrolled": _clean(r[col["Date Enrolled"]]) if "Date Enrolled" in col else None,
                    "workforce": _clean(r[col["Workforce Size"]]) if "Workforce Size" in col else None,
                    "states": _clean(r[col["Hiring Site Locations"]]) if "Hiring Site Locations" in col else None,
                    "everify_plus": _clean(r[col["Opted into E-Verify+"]]) if "Opted into E-Verify+" in col else None,
                })
                result.open_accounts += status == "Open"
            if batch:
                db.execute(insert(models.EVerifyEmployer), batch)
            result.rows += len(batch)
            db.commit()
            if progress is not None:
                progress(i + 1, meta["pages"], result.rows)
        browser.close()
    # Company flags were computed against the old table; recheck lazily.
    db.query(models.Company).update({models.Company.everify_checked: None})
    db.commit()
    return result


def table_loaded(db: Session) -> bool:
    return db.execute(select(models.EVerifyEmployer.id).limit(1)).first() is not None


def lookup(db: Session, name: str) -> models.EVerifyEmployer | None:
    """Best E-Verify match for a company name (Open accounts preferred).

    Exact core-name match on the employer or DBA name first; multi-word keys
    may also prefix-match ("snowflake computing" for "Snowflake Computing
    Inc."). Single words never prefix-match: "apple" must not hit
    "Apple Hospitality".
    """
    E = models.EVerifyEmployer
    keys = match_keys(name)
    # Skip the bare first-word fallback: with 1.27M employers it finds
    # someone ("Scale AI" -> "Scale Labs") far more often than the right one.
    for key in [k for k in keys if k == keys[0] or " " in k]:
        conds = [E.core == key, E.dba_core == key]
        if " " in key:
            conds.append(E.core.between(key + " ", key + " ~"))
        hits = db.execute(select(E).where(or_(*conds)).limit(50)).scalars().all()
        if hits:
            want = normalize_name(name)
            return max(hits, key=lambda e: (
                e.status == "Open",
                want in (normalize_name(e.name), normalize_name(e.dba or "")),
                _workforce_rank(e.workforce),
                e.core == key,
            ))
    return None


def _workforce_rank(size: str | None) -> int:
    """'1,000 to 2,499' -> 1000. Breaks ties toward the bigger employer, so
    'Apple Inc' beats a 20-person 'Apple Consulting' with the same core name."""
    m = re.match(r"[\d,]+", size or "")
    return int(m.group(0).replace(",", "")) if m else 0


def annotate(db: Session, companies) -> None:
    """Fill Company.everify_status for companies not checked recently."""
    if not table_loaded(db):
        return
    stale = date.today() - timedelta(days=_RECHECK_DAYS)
    for c in companies:
        if c is None or (c.everify_checked and c.everify_checked >= stale):
            continue
        hit = lookup(db, c.name)
        c.everify_status = hit.status if hit else None
        c.everify_name = hit.name if hit else None
        c.everify_checked = date.today()
    db.commit()
