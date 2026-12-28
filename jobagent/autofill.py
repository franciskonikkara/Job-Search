"""Open the application in Chrome, fill in what it can, and stop.

It never presses Submit: you review every field and submit yourself. Fills
contact details, work-authorization answers, EEO "decline", uploads the
tailored resume (and cover letter), and types the drafted answers into
matching free-text questions. Required fields it couldn't fill are outlined
in red. A persistent browser profile per browser (data/browser-profile-*)
keeps sign-ins you make there (e.g. a Workday account) for next time.

  python -m jobagent autofill PICK_ID
"""
from __future__ import annotations

import json
import os
import re
import sys

from playwright.sync_api import Frame, sync_playwright

from .config import DATA, full_name, load_profile
from .db import SessionLocal, Pick, log
from .resume_docx import markdown_to_docx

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
  // Ids, names and nearby text of the field's containers: old Greenhouse forms
  // put the resume input in <form id="s3_upload_for_resume">, Workday in a
  // section headed "Resume/CV".
  let ids = '', near = '';
  for (let a = el.parentElement, i = 0; a && i < 8; a = a.parentElement, i++) {
    ids += ' ' + (a.id || '') + ' ' + (a.getAttribute('data-automation-id') || '');
    if (i < 3) { const h = a.querySelector('label, legend, h2, h3, h4, [class*="label"], [class*="title"]'); if (h) near += ' ' + (h.innerText || '').slice(0, 80); }
  }
  // "Autofill from resume" boxes (Ashby, Greenhouse) import a resume to
  // pre-fill the form; they aren't the Resume field itself.
  let importer = false;
  for (let a = el.parentElement, i = 0; a && i < 3; a = a.parentElement, i++) {
    const tx = a.innerText || '';
    if (tx.length < 300 && /autofill|auto-fill|import|parse your resume/i.test(tx)) { importer = true; break; }
  }
  const fileInputs = el.type === 'file'
    ? [...document.querySelectorAll('input[type=file]')].filter(i => !/cover/i.test((i.id || '') + (i.name || ''))).length : 0;
  return {
    importer, ids: q(ids).toLowerCase().replace(/[_-]+/g, ' '), near: q(near).toLowerCase(), fileInputs,
    text: q(t + ' ' + (el.name || '') + ' ' + (el.id || '') + ' ' + (el.placeholder || '')).toLowerCase(),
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


def _answer_for(label: str, answers: dict[str, str]) -> str | None:
    """A drafted answer whose question matches this field's label."""
    if not label or not answers:
        return None
    from difflib import SequenceMatcher
    best, best_r = None, 0.0
    for q, a in answers.items():
        r = SequenceMatcher(None, label[:200], q.lower()[:200]).ratio()
        words = set(re.findall(r"[a-z]{4,}", q.lower()))
        overlap = len(words & set(re.findall(r"[a-z]{4,}", label))) / (len(words) or 1)
        r = max(r, overlap)
        if r > best_r:
            best, best_r = a, r
    return best if best_r >= 0.6 else None


def fill_frame(frame: Frame, values: dict[str, str], resume_path: str | None,
               cover_letter: str | None, cover_path: str | None,
               answers: dict[str, str] | None = None) -> int:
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
                if d["importer"]:
                    continue
                if re.search(r"cover", d["text"] + " " + d["group"] + " " + d["ids"]):
                    if cover_path:
                        el.set_input_files(cover_path)
                        filled += 1
                elif resume_path and (re.search(r"resume|cv\b|attach|curriculum", d["text"] + " " + d["group"] + " " + d["ids"] + " " + d["near"])
                                      or d["fileInputs"] == 1):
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
            drafted = _answer_for(d["own"] or d["text"], answers or {})
            if typ == "textarea" and drafted:
                el.fill(drafted)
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


# Upload buttons and the section each sits in ("resume" / "cover"), judged by
# which word comes first in the nearest container that names one.
_UPLOAD_BUTTONS = """
() => {
  const out = [];
  const els = [...document.querySelectorAll('button, [role="button"], a')];
  els.forEach((b, i) => {
    const t = (b.innerText || b.getAttribute('aria-label') || '').trim();
    if (!/^(attach|upload|browse|choose file|select file|add file)/i.test(t)) return;
    if (!(b.offsetWidth || b.offsetHeight)) return;
    for (let a = b.parentElement, d = 0; a && d < 6; a = a.parentElement, d++) {
      const txt = (a.innerText || '').toLowerCase();
      const r = txt.search(/resume|résumé|\\bcv\\b|curriculum/), c = txt.search(/cover/);
      if (r < 0 && c < 0) continue;
      out.push({ i, kind: c >= 0 && (r < 0 || c < r) ? 'cover' : 'resume' });
      break;
    }
  });
  return out;
}
"""


def _attached(frame: Frame) -> dict[str, bool]:
    return frame.evaluate("""() => {
      const out = { resume: false, cover: false };
      for (const i of document.querySelectorAll('input[type=file]')) {
        if (!i.files || !i.files.length) continue;
        out[/cover/i.test((i.id || '') + (i.name || '') + (i.closest('[id]') || {}).id) ? 'cover' : 'resume'] = true;
      }
      return out;
    }""")


def attach_with_buttons(page, frame: Frame, resume_path: str | None, cover_path: str | None) -> int:
    """New Greenhouse, Ashby and others create the file input only when you
    click Attach. Click it and answer the file chooser with the file."""
    have = _attached(frame)
    want = {"resume": resume_path, "cover": cover_path}
    done = 0
    tried: set[str] = set()
    for _ in range(4):
        # Re-read the buttons each time: an upload changes the page.
        todo = [b for b in frame.evaluate(_UPLOAD_BUTTONS)
                if want[b["kind"]] and not have.get(b["kind"]) and b["kind"] not in tried]
        if not todo:
            break
        b = todo[0]
        kind, path = b["kind"], want[b["kind"]]
        tried.add(kind)
        try:
            with page.expect_file_chooser(timeout=4000) as fc:
                frame.locator("button, [role='button'], a").nth(b["i"]).click(timeout=3000)
            fc.value.set_files(path)
            frame.wait_for_timeout(800)
            have[kind] = True
            done += 1
        except Exception:  # noqa: BLE001 - not an upload button after all
            continue
    return done


def _wait_for_form(page) -> None:
    """Ashby, Workday and other single-page apps draw the form after load."""
    try:
        page.wait_for_function(
            "() => document.querySelectorAll('input:not([type=hidden]), textarea, select').length >= 3"
            " || [...document.querySelectorAll('iframe')].some(f => /greenhouse|lever|workday|ashby|icims|smartrecruiters/.test(f.src))",
            timeout=12000)
        page.wait_for_timeout(1200)
    except Exception:  # noqa: BLE001 - fill whatever is there
        pass


def _cover_docx(pick: Pick) -> str | None:
    if not pick.cover_letter or not pick.resume_path:
        return None
    path = pick.resume_path.replace("_Resume_", "_CoverLetter_")
    if not os.path.exists(path):
        markdown_to_docx(pick.cover_letter, path, header=False)
    return path


def run(pick_id: int) -> None:
    db = SessionLocal()
    try:
        pick = db.get(Pick, pick_id)
        if pick is None:
            print(f"Pick {pick_id} not found")
            return
        url = application_url(pick.job.url)
        resume = pick.resume_path if pick.resume_path and os.path.exists(pick.resume_path) else None
        if resume is None:
            # Not tailored yet: attach your master resume instead.
            from .master import path as master_path
            resume = master_path()
        cover_path, cover_text = _cover_docx(pick), pick.cover_letter
        answers = json.loads(pick.answers or "{}")
        log(db, "autofill_opened", f"{pick.job.title} at {pick.job.company.name}",
            job_id=pick.job_id)
        db.commit()
    finally:
        db.close()

    profile = load_profile()
    values = _values(profile)
    preferred = "msedge" if profile.get("autofill_browser") == "edge" else "chrome"
    channels = [preferred, "msedge" if preferred == "chrome" else "chrome", None]
    with sync_playwright() as p:
        ctx = None
        for channel in channels:
            user_dir = os.path.join(DATA, f"browser-profile-{channel or 'chromium'}")
            try:
                ctx = p.chromium.launch_persistent_context(
                    user_dir, channel=channel, headless=False, no_viewport=True,
                    args=["--start-maximized"])
                break
            except Exception:  # noqa: BLE001 - try the next browser
                continue
        if ctx is None:
            print("No browser found. Install Chrome, or run: python -m playwright install chromium")
            return
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:  # noqa: BLE001 - some pages never go idle
            pass
        _wait_for_form(page)
        for label in ("Apply for this job", "Apply now", "Apply"):
            btn = page.get_by_role("button", name=label, exact=False)
            link = page.get_by_role("link", name=label, exact=False)
            target = btn if btn.count() else link if link.count() else None
            if target is not None and not page.query_selector("input[type=file]"):
                try:
                    target.first.click(timeout=3000)
                    page.wait_for_timeout(1500)
                    _wait_for_form(page)
                except Exception:  # noqa: BLE001
                    pass
                break
        filled = missing = 0
        for f in list(page.frames):
            try:  # a frame that closes mid-fill shouldn't stop the rest
                filled += fill_frame(f, values, resume, cover_text, cover_path, answers)
                filled += attach_with_buttons(page, f, resume, cover_path)
                missing += f.evaluate(_HIGHLIGHT)
            except Exception:  # noqa: BLE001
                continue
        print(f"Filled {filled} fields; {missing} required field(s) still need you "
              "(outlined in red). Review everything, then press Submit yourself.")
        while ctx.pages:
            try:
                ctx.pages[0].wait_for_event("close", timeout=0)
            except Exception:  # noqa: BLE001
                break
        ctx.close()


if __name__ == "__main__":
    run(int(sys.argv[1]))
