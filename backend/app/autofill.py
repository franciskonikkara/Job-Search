"""Open a job's application form and pre-fill it. You review and press Submit.

    python -m app.autofill <pick_id>

Opens the posting in Microsoft Edge (falls back to Chrome) with a persistent
profile at data/browser-profile, so sign-ins and cookies survive between runs.
Fills contact details, links, work-authorization answers, EEO "decline"
answers and stock answers from your profile, attaches the tailored resume, and
outlines in red any required field it couldn't fill. It never clicks Submit and
never solves CAPTCHAs; the window stays open until you close it.

Works best on Greenhouse, Lever and Ashby forms (including Greenhouse forms
embedded in company career pages). Other sites get a best-effort fill.
"""
from __future__ import annotations

import os
import re
import sys

from playwright.sync_api import Frame, sync_playwright

from . import models
from .config import get_settings
from .database import SessionLocal
from .profile import full_name, load_profile
from .resume_docx import markdown_to_docx

settings = get_settings()

_DECLINE = ("decline", "don't wish", "do not wish", "prefer not", "not to answer",
            "not to disclose", "choose not")

# (pattern on the field's label/name text, profile value key). First match wins.
_TEXT_RULES: list[tuple[str, str]] = [
    (r"preferred (first )?name", "first_name"),
    (r"first[\s_-]?name|given name", "first_name"),
    (r"last[\s_-]?name|family name|surname", "last_name"),
    (r"full[\s_-]?name|^\s*name\b|your name|legal name", "full_name"),
    (r"e-?mail", "email"),
    (r"phone|mobile|telephone", "phone"),
    (r"linkedin", "linkedin_url"),
    (r"github", "github_url"),
    (r"website|portfolio|personal (site|url)", "website_or_github"),
    (r"current (company|employer)|most recent (company|employer)|employer", "current_company"),
    (r"current (title|role|position)|job title", "current_title"),
    (r"school|university|college|institution", "school"),
    (r"degree", "degree"),
    (r"location|city|where are you (based|located)|address", "location"),
]

# Questions answered by choosing an option (select / radio / combobox).
_CHOICE_RULES: list[tuple[str, str]] = [
    (r"sponsor|visa|immigration", "requires_sponsorship"),
    (r"authori[sz]ed to work|legally (authori[sz]ed|eligible|permitted)|"
     r"eligible to work|right to work|work authori[sz]ation", "authorized_to_work_us"),
    (r"relocat", "willing_to_relocate"),
    (r"how did you (hear|find|learn)|source|referred", "how_did_you_hear"),
    (r"gender|sex\b|race|ethnic|hispanic|latino|veteran|disabilit|"
     r"sexual orientation|transgender|lgbt", "eeo_decline"),
]

_FREE_TEXT_RULES: list[tuple[str, str]] = [
    (r"salary|compensation|pay expectation", "salary_expectation"),
    (r"start date|earliest|available to start|notice period", "earliest_start"),
]

# JS: a lower-cased description of a form control (label, aria, name, ...).
_DESCRIBE = """
el => {
  const q = s => (s || '').replace(/\\s+/g, ' ').trim();
  let t = '';
  if (el.id) {
    const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
    if (l) t = l.innerText;
  }
  if (!t) t = el.getAttribute('aria-label') || '';
  const lb = el.getAttribute('aria-labelledby');
  if (!t && lb) t = lb.split(/\\s+/).map(id => (document.getElementById(id) || {}).innerText || '').join(' ');
  if (!t) { const l = el.closest('label'); if (l) t = l.innerText; }
  let group = '';
  const fs = el.closest('fieldset');
  if (fs) { const lg = fs.querySelector('legend'); if (lg) group = lg.innerText; }
  if (!t || el.type === 'radio' || el.type === 'checkbox') {
    const c = el.closest('.field, .application-question, [class*="question"], [class*="field"]');
    if (c) { const l = c.querySelector('label, legend, .text, [class*="label"]'); if (l && !group) group = l.innerText; }
  }
  return {
    text: q(t + ' ' + (el.name || '') + ' ' + (el.placeholder || '')).toLowerCase(),
    group: q(group).toLowerCase(),
    own: q(t).toLowerCase(),
    required: el.required || el.getAttribute('aria-required') === 'true' || /\\*\\s*$/.test(q(t)),
    visible: !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length),
    value: el.value || '',
    type: (el.type || el.tagName).toLowerCase(),
    role: el.getAttribute('role') || '',
  };
}
"""

_HIGHLIGHT = """
() => {
  let n = 0;
  for (const el of document.querySelectorAll('input, textarea, select')) {
    const req = el.required || el.getAttribute('aria-required') === 'true';
    if (!req || el.type === 'hidden') continue;
    const empty = (el.type === 'checkbox' || el.type === 'radio')
      ? !document.querySelector(`input[name="${CSS.escape(el.name)}"]:checked`)
      : !el.value;
    if (empty) { el.style.outline = '3px solid #e5484d'; n++; }
  }
  return n;
}
"""


def _values(profile: dict) -> dict[str, str]:
    a = profile.get("answers") or {}
    v = {k: str(profile.get(k) or "") for k in (
        "first_name", "last_name", "email", "phone", "linkedin_url",
        "github_url", "website", "current_company", "current_title", "school",
        "degree", "location", "authorized_to_work_us", "requires_sponsorship")}
    v["full_name"] = full_name(profile)
    v["website_or_github"] = v["website"] or v["github_url"]
    v["how_did_you_hear"] = a.get("how_did_you_hear") or ""
    v["willing_to_relocate"] = a.get("willing_to_relocate") or ""
    v["eeo_decline"] = "__decline__"
    v["salary_expectation"] = a.get("salary_expectation") or ""
    v["earliest_start"] = a.get("earliest_start") or ""
    return v


def _match(rules, text: str) -> str | None:
    for pattern, key in rules:
        if re.search(pattern, text):
            return key
    return None


def _option_matches(option_text: str, want: str) -> bool:
    o = option_text.strip().lower()
    if want == "__decline__":
        return any(d in o for d in _DECLINE)
    w = want.strip().lower()
    if w in ("yes", "no"):
        return o == w or o.startswith(w + ",") or o.startswith(w + " ")
    return bool(w) and (w in o or o in w)


def application_url(url: str) -> str:
    if "jobs.lever.co" in url and not url.rstrip("/").endswith("/apply"):
        return url.rstrip("/") + "/apply"
    if "jobs.ashbyhq.com" in url and "/application" not in url:
        return url.rstrip("/") + "/application"
    return url


def fill_frame(frame: Frame, values: dict[str, str], resume_path: str | None,
               cover_letter: str | None, cover_path: str | None) -> int:
    filled = 0
    for el in frame.query_selector_all("input, textarea, select"):
        try:
            d = el.evaluate(_DESCRIBE)
        except Exception:  # noqa: BLE001 - detached/stale element
            continue
        typ = d["type"]
        if typ in ("hidden", "submit", "button", "image", "reset", "search"):
            continue
        try:
            if typ == "file":
                if re.search(r"cover", d["text"] + " " + d["group"]):
                    if cover_path:
                        el.set_input_files(cover_path)
                        filled += 1
                elif resume_path and re.search(r"resume|cv\b|attach", d["text"] + " " + d["group"]):
                    el.set_input_files(resume_path)
                    filled += 1
                continue
            if not d["visible"]:
                continue
            if typ == "radio":
                key = _match(_CHOICE_RULES, d["group"])
                if key and values.get(key) and _option_matches(d["own"], values[key]):
                    el.check()
                    filled += 1
                continue
            if typ == "checkbox":
                continue
            if typ == "select-one" or el.evaluate("e => e.tagName") == "SELECT":
                if d["value"]:
                    continue
                key = _match(_CHOICE_RULES, d["text"] + " " + d["group"])
                if not key or not values.get(key):
                    continue
                options = el.evaluate(
                    "e => Array.from(e.options).map(o => [o.value, o.text])")
                for val, text in options:
                    if val and _option_matches(text, values[key]):
                        el.select_option(value=val)
                        filled += 1
                        break
                continue
            if d["value"]:
                continue
            if typ == "textarea" and re.search(r"cover letter", d["text"]):
                if cover_letter:
                    el.fill(cover_letter)
                    filled += 1
                continue
            if d["role"] == "combobox":
                key = _match(_CHOICE_RULES, d["text"] + " " + d["group"])
                want = values.get(key or "")
                if want:
                    el.click()
                    el.fill("Decline" if want == "__decline__" else want)
                    frame.wait_for_timeout(400)
                    el.press("Enter")
                    filled += 1
                    continue
            key = (_match(_TEXT_RULES, d["text"])
                   or _match(_FREE_TEXT_RULES, d["text"]))
            if key and values.get(key):
                el.fill(values[key])
                filled += 1
                continue
            key = _match(_CHOICE_RULES, d["text"])
            if key and values.get(key) and values[key] != "__decline__":
                el.fill(values[key])
                filled += 1
        except Exception:  # noqa: BLE001 - one odd field shouldn't stop the rest
            continue
    return filled


def _cover_docx(pick: models.DailyPick) -> str | None:
    if not pick.cover_letter or not pick.tailored_resume_path:
        return None
    path = pick.tailored_resume_path.replace("_Resume_", "_CoverLetter_")
    if not os.path.exists(path):
        markdown_to_docx(pick.cover_letter, path, header=False)
    return path


def run(pick_id: int) -> None:
    db = SessionLocal()
    try:
        pick = db.get(models.DailyPick, pick_id)
        if pick is None or not pick.job.job_url:
            print(f"Pick {pick_id} not found or has no job URL")
            return
        profile = load_profile()
        url = application_url(pick.job.job_url)
        resume = pick.tailored_resume_path
        if resume and not os.path.exists(resume):
            resume = None
        cover_path = _cover_docx(pick)
        cover_text = pick.cover_letter
    finally:
        db.close()

    values = _values(profile)
    user_dir = os.path.abspath(os.path.join(settings.data_dir, "browser-profile"))
    with sync_playwright() as p:
        ctx = None
        for channel in ("msedge", "chrome", None):
            try:
                ctx = p.chromium.launch_persistent_context(
                    user_dir, channel=channel, headless=False,
                    no_viewport=True, args=["--start-maximized"])
                break
            except Exception:  # noqa: BLE001 - try the next browser
                continue
        if ctx is None:
            print("No browser found. Install Edge/Chrome or run: "
                  "python -m playwright install chromium")
            return
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:  # noqa: BLE001 - some pages never go idle
            pass
        # Some pages show the form only after clicking "Apply".
        for label in ("Apply for this job", "Apply now", "Apply"):
            btn = page.get_by_role("button", name=label, exact=False)
            link = page.get_by_role("link", name=label, exact=False)
            target = btn if btn.count() else link if link.count() else None
            if target is not None and not page.query_selector("input[type=file]"):
                try:
                    target.first.click(timeout=3000)
                    page.wait_for_timeout(2500)
                except Exception:  # noqa: BLE001
                    pass
                break
        filled = 0
        for frame in page.frames:
            filled += fill_frame(frame, values, resume, cover_text, cover_path)
        missing = sum(f.evaluate(_HIGHLIGHT) for f in page.frames)
        print(f"Filled {filled} fields; {missing} required field(s) still need you "
              f"(outlined in red). Review everything, then press Submit yourself.")
        # Keep the browser open until the user closes it.
        while ctx.pages:
            try:
                ctx.pages[0].wait_for_event("close", timeout=0)
            except Exception:  # noqa: BLE001
                break
        ctx.close()


if __name__ == "__main__":
    run(int(sys.argv[1]))
