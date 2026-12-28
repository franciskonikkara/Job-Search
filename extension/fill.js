// Job Desk Autofill: fills the job application on the current page from your
// saved profile. Injected into every frame of the tab when you click "Fill
// this page" (or press Alt+Shift+F). It never clicks Submit, Next or any
// consent box: you review every field and submit yourself.
//
// Defines globalThis.__jobDeskFill(data) -> {filled, needs, frame, top}.
(() => {
  if (globalThis.__jobDeskFill) return;

  const DECLINE = ["decline", "don't wish", "do not wish", "dont wish", "prefer not",
    "not to answer", "not to disclose", "choose not", "not wish to", "rather not",
    "not want to", "don't want to", "dont want to", "decline to", "not specified"];

  // Field description -> profile key. First match wins, so specific rules
  // come before broad ones ("preferred name" before "name").
  const TEXT_RULES = [
    [/preferred (first )?name|nickname/, "preferred_name"],
    [/middle name/, null],
    [/first[\s_-]?name|given name|fname\b/, "first_name"],
    [/last[\s_-]?name|family name|surname|lname\b/, "last_name"],
    [/full[\s_-]?name|^\s*name\b|your name|legal name|candidate name|signature/, "full_name"],
    [/e-?mail/, "email"],
    [/phone|mobile|telephone|cell\b/, "phone"],
    [/linked\s?in/, "linkedin_url"],
    [/github/, "github_url"],
    [/twitter|x\.com/, null],
    [/website|portfolio|personal (site|url|page)|blog\b|other url|url\b/, "website_or_github"],
    [/(current|most recent|present) (company|employer)|^\s*(company|employer)( name)?\s*$|employer name/, "current_company"],
    [/(current|most recent|present) (job )?(title|role|position)|^\s*(job )?title\s*$|job title/, "current_title"],
    [/school|university|college|institution/, "school"],
    [/field of study|major|discipline|area of study/, "major"],
    [/degree/, "degree"],
    [/\bgpa\b|grade point/, "gpa"],
    [/graduat(ion|e) (date|year)|expected graduation|year of graduation|class of/, "graduation"],
    [/years of (relevant |professional |work )?experience|how many years/, "years_experience"],
    [/salary|compensation|pay (expectation|requirement)|desired pay/, "salary_expectation"],
    [/notice period/, "notice_period"],
    [/start date|earliest|available to start|availability|when can you start/, "earliest_start"],
    [/pronoun/, "pronouns"],
    [/address line 2|apt|suite|unit\b/, null],
    [/street|address( line)?( 1)?$|^\s*address\b|mailing address/, "address"],
    [/zip|postal/, "zip"],
    [/\bcity\b|town/, "city"],
    [/\bstate\b|province|region/, "state"],
    [/country/, "country"],
    [/location|where are you (based|located)|current residence|city,? state|where do you (intend|plan|expect) to work|where will you (work|be working)/, "location"],
  ];

  // Questions answered by picking an option (select, radio, combobox).
  const CHOICE_RULES = [
    // Before the sponsorship rule: "Do you have an active immigration case
    // (H-1B extension, green card)?" is a different question.
    [/active immigration|pending immigration|immigration (case|petition|process)|green card (process|application|petition)|i-140|perm (process|application)/, "immigration_case"],
    [/sponsor|visa status|immigration|h-?1b|work permit/, "requires_sponsorship"],
    [/authori[sz]ed to work|legally (authori[sz]ed|eligible|permitted)|eligible to work|right to work|work authori[sz]ation/, "authorized_to_work_us"],
    [/u\.?s\.? citizen|citizenship status|are you a citizen/, "us_citizen"],
    [/18 years|age of 18|over 18|at least 18/, "over_18"],
    [/relocat/, "willing_to_relocate"],
    [/how did you (hear|find|learn)|where did you (hear|find)|source of (application|referral)|referral source/, "how_did_you_hear"],
    [/hispanic|latino|latinx/, "hispanic"],
    [/gender|\bsex\b/, "gender"],
    [/\brace\b|ethnic/, "race"],
    [/veteran|military (service|status)|protected veteran/, "veteran"],
    [/disabilit/, "disability"],
    [/sexual orientation|transgender|lgbt/, "eeo_other"],
    [/where do you (intend|plan|expect) to work|which country|country (of|where you) (residence|reside|live)|country/, "country"],
    [/\bstate\b|province/, "state"],
    [/years of (relevant |professional |work )?experience|how many years/, "years_experience"],
    [/degree|education level|highest level/, "degree_level"],
    [/previously (worked|been employed)|former employee|worked (for|at) .* before/, "previously_employed"],
  ];

  const norm = s => (s || "").replace(/\s+/g, " ").trim();
  const low = s => norm(s).toLowerCase();
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length)
    && getComputedStyle(el).visibility !== "hidden";

  function labelText(el) {
    let t = "";
    if (el.id) {
      try {
        const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
        if (l) t = l.innerText;
      } catch (_) { /* odd ids */ }
    }
    if (!t) t = el.getAttribute("aria-label") || "";
    const lb = el.getAttribute("aria-labelledby");
    if (!t && lb) t = lb.split(/\s+/).map(id => (document.getElementById(id) || {}).innerText || "").join(" ");
    if (!t) { const l = el.closest("label"); if (l) t = l.innerText; }
    if (!t) {
      // Workday and other React forms put the label in a wrapper.
      const w = el.closest('[data-automation-id^="formField"], .field, .form-group, .application-question, [class*="question"], [class*="Field"], [class*="field"]');
      if (w) { const l = w.querySelector("label, legend, [class*='label'], [class*='Label']"); if (l) t = l.innerText; }
    }
    return norm(t);
  }

  function groupText(el) {
    const fs = el.closest("fieldset");
    if (fs) { const lg = fs.querySelector("legend"); if (lg && norm(lg.innerText)) return norm(lg.innerText); }
    const rg = el.closest('[role="radiogroup"], [role="group"]');
    if (rg) {
      const lb = rg.getAttribute("aria-labelledby");
      const t = rg.getAttribute("aria-label") || (lb ? lb.split(/\s+/).map(id => (document.getElementById(id) || {}).innerText || "").join(" ") : "");
      if (norm(t)) return norm(t);
    }
    let c = el.parentElement;
    for (let i = 0; c && i < 6; i++, c = c.parentElement) {
      const l = c.querySelector(":scope > label, :scope > legend, :scope > div > label, :scope > p, :scope > span[class*='label'], :scope > div[class*='label'], :scope > div[class*='question']");
      if (l && !l.contains(el) && norm(l.innerText).length > 3) return norm(l.innerText);
    }
    return "";
  }

  function describe(el) {
    const own = labelText(el);
    const extra = [el.name, el.id, el.placeholder, el.getAttribute("autocomplete"),
      el.getAttribute("data-automation-id")].filter(Boolean).join(" ").replace(/[_\-[\]]+/g, " ");
    return { own: low(own), text: low(own + " " + extra), required: isRequired(el, own) };
  }

  function isRequired(el, label) {
    return el.required || el.getAttribute("aria-required") === "true" || /\*\s*$/.test(label || "");
  }

  function match(rules, text) {
    for (const [re, key] of rules) if (re.test(text)) return { key };
    return null;
  }

  // React / Vue / Angular only notice changes made through the native setter
  // followed by real input events.
  function setValue(el, value) {
    const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype
      : el instanceof HTMLSelectElement ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, "value").set;
    el.focus({ preventScroll: true });
    setter.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    el.dispatchEvent(new Event("blur", { bubbles: true }));
  }

  function mark(el, ok) {
    const t = el.type === "radio" || el.type === "checkbox" ? (el.closest("label") || el.parentElement || el) : el;
    t.style.outline = ok ? "2px solid #2f9e6b" : "3px solid #e5484d";
    t.style.outlineOffset = "2px";
    t.dataset.jobdesk = ok ? "filled" : "needs";
  }

  function optionMatches(text, want) {
    const o = low(text);
    if (!o || !want) return false;
    if (want === "__decline__") return DECLINE.some(d => o.includes(d));
    const w = low(want);
    if (w === "yes" || w === "no") return o === w || o.startsWith(w + ",") || o.startsWith(w + " ") || o.startsWith(w + ".") || o.startsWith(w + " -");
    return o === w || (w.length > 2 && (o.includes(w) || (o.length > 3 && w.includes(o))));
  }

  // Expand short answers into the wordings forms tend to use.
  function wants(key, v) {
    if (!v) return [];
    if (v === "__decline__") return ["__decline__"];
    const out = [v];
    if (key === "country" && /^(us|usa|united states)/i.test(v)) out.push("United States", "United States of America", "USA", "US");
    if (key === "state" && STATES[v.toUpperCase()]) out.push(STATES[v.toUpperCase()]);
    if (key === "state") { const ab = Object.keys(STATES).find(k => STATES[k].toLowerCase() === v.toLowerCase()); if (ab) out.push(ab); }
    if (key === "veteran" && /^no/i.test(v)) out.push("I am not a protected veteran", "not a protected veteran", "No");
    if (key === "disability" && /^no/i.test(v)) out.push("No, I do not have a disability", "No, I don't have a disability", "No");
    if (key === "requires_sponsorship" && /^yes/i.test(v)) out.push("Yes", "Will require");
    if (key === "requires_sponsorship" && /^no/i.test(v)) out.push("No", "Will not require");
    if (key === "degree_level") out.push(v.replace(/'s$/, ""), v.replace("Doctorate", "PhD"));
    if ((key === "location" || key === "city") && v.includes(",")) out.push(v.split(",")[0].trim());
    return out;
  }

  // "0-1 years", "1 - 3", "3+", "Less than 2": does the range hold n?
  function yearsMatch(text, n) {
    const t = low(text).replace(/–|—/g, "-");
    const nums = (t.match(/\d+(\.\d+)?/g) || []).map(Number);
    if (!nums.length) return /^no|none|less than 1|0/.test(t) && n < 1;
    if (/less than|under|fewer|</.test(t)) return n < nums[0];
    if (/\+|or more|more than|over|above/.test(t)) return n >= nums[0];
    if (nums.length >= 2) return n >= nums[0] && n <= nums[1];
    return n === nums[0];
  }

  function pickOption(options, key, v) {
    if (key === "years_experience" && v !== "" && !isNaN(+v)) {
      const o = options.find(o => yearsMatch(o.text, +v));
      if (o) return o;
    }
    for (const w of wants(key, v)) {
      const o = options.find(o => optionMatches(o.text, w));
      if (o) return o;
    }
    return null;
  }

  // ---- Answers to free-text questions -------------------------------------
  const words = s => new Set((low(s).match(/[a-z]{4,}/g) || []));
  function answerFor(label, qa) {
    if (!label || !qa || !qa.length) return null;
    const lw = words(label);
    let best = null, bestR = 0;
    for (const { q, a } of qa) {
      if (!q || !a) continue;
      const qw = words(q);
      if (!qw.size) continue;
      let hit = 0; for (const w of qw) if (lw.has(w)) hit++;
      const r = Math.max(hit / qw.size, hit / (lw.size || 1));
      if (r > bestR) { best = a; bestR = r; }
    }
    return bestR >= 0.6 ? best : null;
  }

  function b64ToFile(f) {
    const bin = atob(f.b64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return new File([bytes], f.name, { type: f.type || "application/octet-stream" });
  }

  function attach(input, file) {
    const dt = new DataTransfer();
    dt.items.add(file);
    input.files = dt.files;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }

  // Type without leaving the field: a blur would close a dropdown's menu.
  function typeValue(el, value) {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  }
  const press = (el, type) => el.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, view: window, button: 0 }));

  // Custom dropdowns (React-Select, Workday, Ashby): open, then click the option.
  async function chooseCustom(el, key, v) {
    const isInput = el.tagName === "INPUT";
    el.scrollIntoView({ block: "center" });
    // React-Select opens on mousedown on its control, not on click.
    const control = el.closest('[class*="control"], [class*="Control"]') || el;
    press(control, "mousedown");
    el.focus({ preventScroll: true });
    el.click();
    const tries = isInput ? [...wants(key, v).filter(w => w !== "__decline__").slice(0, 2), ""] : [null];
    for (const typed of tries) {
      if (isInput && typed !== null) {
        if (typed) typeValue(el, typed);
        el.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", code: "ArrowDown", keyCode: 40, bubbles: true }));
      }
      if (await pickFromMenu(el, key, v)) return true;
    }
    el.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", code: "Escape", keyCode: 27, bubbles: true }));
    if (isInput && el.value) typeValue(el, "");
    return false;
  }

  async function pickFromMenu(el, key, v) {
    for (let i = 0; i < 8; i++) {
      await sleep(120);
      // Only the list this dropdown controls, when it says which one it is.
      const ctl = el.getAttribute("aria-controls") || el.getAttribute("aria-owns");
      const root = (ctl && document.getElementById(ctl)) || document;
      const opts = [...root.querySelectorAll('[role="option"], [data-automation-id="promptOption"], .select__option')]
        .filter(visible).map(o => ({ el: o, text: o.innerText || o.textContent }));
      if (!opts.length) continue;
      const o = pickOption(opts, key, v);
      if (o) {
        o.el.scrollIntoView({ block: "nearest" });
        press(o.el, "mousedown"); press(o.el, "mouseup"); o.el.click();
        await sleep(120);
        return true;
      }
      return false;
    }
    return false;
  }

  // ---- Main -----------------------------------------------------------------
  async function fill(data) {
    const p = data.profile || {};
    const v = Object.assign({}, p);
    v.full_name = [p.first_name, p.last_name].filter(Boolean).join(" ");
    v.preferred_name = p.preferred_name || p.first_name;
    v.website_or_github = p.website || p.github_url || p.linkedin_url;
    for (const k of ["gender", "hispanic", "race", "veteran", "disability", "eeo_other"]) {
      if (!v[k] || /decline|don't wish|prefer not/i.test(v[k])) v[k] = "__decline__";
    }
    const qa = [...(data.answers || []), ...(p.qa || [])];
    const filled = [], needs = [], selects = [];
    const done = new Set();

    // Single-page forms draw themselves late: wait up to 8s for some fields.
    for (let i = 0; i < 32 && document.querySelectorAll("input:not([type=hidden]), textarea, select").length < 3; i++) await sleep(250);

    const fields = [...document.querySelectorAll("input, textarea, select, [role='combobox'], button[aria-haspopup='listbox']")]
      .filter(el => !el.disabled && !el.readOnly || el.getAttribute("role") === "combobox");

    // Text inputs and selects.
    for (const el of fields) {
      const type = (el.type || "").toLowerCase();
      if (["hidden", "submit", "button", "reset", "image", "file", "radio", "checkbox", "password", "search"].includes(type) && el.tagName !== "BUTTON") continue;
      if (!visible(el) && el.tagName !== "SELECT") continue;
      if (el.closest('[aria-hidden="true"]') || (el.tabIndex === -1 && getComputedStyle(el).opacity === "0")) continue;
      const d = describe(el);
      if (!d.text.trim()) continue;

      // Selects and dropdowns first: their questions are choice questions.
      const isSelect = el.tagName === "SELECT";
      const isCustom = el.getAttribute("role") === "combobox" || el.getAttribute("aria-haspopup") === "listbox";
      if (isSelect || isCustom) {
        const m = match(CHOICE_RULES, d.text) || match(TEXT_RULES, d.text);
        const want = m && m.key && v[m.key];
        if (!want) { if (d.required && !hasValue(el)) needs.push(mark(el, false) || d.own); continue; }
        if (isSelect) {
          if (el.selectedIndex > 0 && el.value) continue;
          const opts = [...el.options].map(o => ({ el: o, text: o.text, value: o.value })).filter(o => o.value !== "");
          const o = pickOption(opts, m.key, want);
          if (o) { setValue(el, o.value); mark(el, true); filled.push(d.own || m.key); }
          else if (d.required) { mark(el, false); needs.push(d.own); }
        } else if (el.tagName === "INPUT") {
          // Typeahead dropdowns (React-Select and friends): the extension
          // picks these through the page's own component first.
          if (hasValue(el) || selectedText(el)) continue;
          el.dataset.jobdeskSel = String(selects.length);
          selects.push({ sel: `[data-jobdesk-sel="${selects.length}"]`, key: m.key, value: String(want),
            wants: wants(m.key, want), years: m.key === "years_experience" ? +want : null, label: d.own, required: d.required });
        } else {
          if (hasValue(el)) continue;
          const ok = await chooseCustom(el, m.key, want);
          if (ok) { mark(el, true); filled.push(d.own || m.key); } else if (d.required) { mark(el, false); needs.push(d.own); }
        }
        done.add(el);
        continue;
      }
      if (el.value) continue;

      // Free-text questions: drafted answers first, then cover letter.
      if (el.tagName === "TEXTAREA") {
        const a = answerFor(d.own, qa);
        if (a) { setValue(el, a); mark(el, true); filled.push(d.own); continue; }
        if (/cover letter/.test(d.text) && data.cover_letter) { setValue(el, data.cover_letter); mark(el, true); filled.push("cover letter"); continue; }
      }
      const m = match(TEXT_RULES, d.text);
      const val = m && m.key ? v[m.key] : "";
      if (val) { setValue(el, String(val)); mark(el, true); filled.push(d.own || m.key); continue; }
      if (el.tagName !== "TEXTAREA") {
        const a = answerFor(d.own, qa);
        if (a && a.length < 300) { setValue(el, a); mark(el, true); filled.push(d.own); continue; }
      }
      if (d.required) { mark(el, false); needs.push(d.own || el.name); }
    }

    // Radio groups (Yes/No questions, EEO).
    const groups = new Map();
    for (const r of document.querySelectorAll('input[type="radio"], [role="radio"]')) {
      const name = r.name || (r.closest('[role="radiogroup"]') || r.parentElement).outerHTML.slice(0, 80);
      if (!groups.has(name)) groups.set(name, []);
      groups.get(name).push(r);
    }
    for (const radios of groups.values()) {
      if (radios.some(r => r.checked || r.getAttribute("aria-checked") === "true")) continue;
      const q = low(groupText(radios[0]));
      const m = match(CHOICE_RULES, q);
      const want = m && v[m.key];
      const opts = radios.map(r => ({ el: r, text: labelText(r) || r.value || r.innerText }));
      const o = want && pickOption(opts, m.key, want);
      if (o) { o.el.click(); mark(o.el, true); filled.push(q.slice(0, 60) || m.key); }
      else if (radios.some(r => r.required || r.getAttribute("aria-required") === "true")) { mark(radios[0], false); needs.push(q.slice(0, 60)); }
    }

    // Yes / No toggle buttons (Ashby and others): two buttons, no radio inputs.
    const seen = new Set();
    for (const b of document.querySelectorAll('button, [role="button"]')) {
      if (!/^(yes|no)$/i.test(norm(b.innerText)) || !visible(b)) continue;
      const box = b.parentElement;
      if (!box || seen.has(box)) continue;
      const pair = [...box.querySelectorAll(':scope > button, :scope > [role="button"], :scope > * > button')]
        .filter(x => /^(yes|no)$/i.test(norm(x.innerText)));
      if (pair.length !== 2) continue;
      seen.add(box);
      const chosen = pair.some(x => x.getAttribute("aria-pressed") === "true" || x.getAttribute("aria-checked") === "true"
        || /\b(active|selected|checked|isSelected|_active|is-active)\b/i.test(x.className) || x.dataset.state === "on");
      if (chosen) continue;
      const q = low(groupText(b));
      const m = match(CHOICE_RULES, q);
      const want = m && v[m.key];
      const o = want && pickOption(pair.map(x => ({ el: x, text: x.innerText })), m.key, want);
      if (o) { o.el.click(); mark(o.el, true); filled.push(q.slice(0, 60) || m.key); }
      else if (/\*\s*$/.test(q) || box.closest('[aria-required="true"]')) { mark(box, false); needs.push(q.slice(0, 60)); }
    }

    // Resume and cover letter uploads.
    const files = [...document.querySelectorAll('input[type="file"]')].filter(i => !i.files || !i.files.length);
    for (const input of files) {
      // Skip "Autofill from resume" import boxes: they re-fill the form from the file.
      let importer = false;
      for (let a = input.parentElement, i = 0; a && i < 3; a = a.parentElement, i++) {
        const tx = a.innerText || "";
        if (tx.length < 300 && /autofill|auto-fill|import|parse your resume/i.test(tx)) { importer = true; break; }
      }
      if (importer) continue;
      const t = low(labelText(input) + " " + groupText(input) + " " + (input.name || "") + " " + (input.id || "") + " " + (input.getAttribute("data-automation-id") || ""));
      // Container ids: old Greenhouse forms wrap the input in
      // <form id="s3_upload_for_resume">, Workday in data-automation-id="resumeSection".
      let ids = "";
      for (let a = input.parentElement, i = 0; a && i < 8; a = a.parentElement, i++) ids += " " + (a.id || "") + " " + (a.getAttribute("data-automation-id") || "");
      ids = low(ids.replace(/[_-]+/g, " "));
      const isCover = /cover/.test(t + " " + ids);
      const others = files.filter(i => i !== input && !/cover/i.test((i.id || "") + (i.name || ""))).length;
      const isResume = !isCover && (/resume|résumé|\bcv\b|curriculum|attach/.test(t + " " + ids) || others === 0);
      try {
        if (isResume && data.resume) { attach(input, b64ToFile(data.resume)); filled.push("resume (" + data.resume.name + ")"); markFile(input, true); }
        else if (isCover && data.cover_letter) {
          attach(input, new File([data.cover_letter], "Cover_Letter.txt", { type: "text/plain" }));
          filled.push("cover letter file"); markFile(input, true);
        }
      } catch (e) { needs.push("upload: " + (e.message || e)); }
    }

    // Attach buttons that create the file input only when clicked (new
    // Greenhouse, Ashby): report them so the extension can use them.
    const attached = { resume: false, cover: false };
    for (const i of document.querySelectorAll('input[type="file"]')) {
      if (i.files && i.files.length) attached[/cover/i.test((i.id || "") + (i.name || "")) ? "cover" : "resume"] = true;
    }
    const pending = [];
    if (data.resume && !attached.resume && uploadButton("resume")) pending.push("resume");
    if (data.cover_letter && !attached.cover && uploadButton("cover")) pending.push("cover");
    return { pending, selects, filled: filled.length, needs: needs.filter(Boolean), names: filled, top: window === window.top, url: location.href };
  }

  function uploadButton(kind) {
    for (const b of document.querySelectorAll('button, [role="button"], a')) {
      const t = norm(b.innerText || b.getAttribute("aria-label") || "");
      if (!/^(attach|upload|browse|choose file|select file|add file)/i.test(t) || !visible(b)) continue;
      for (let a = b.parentElement, d = 0; a && d < 6; a = a.parentElement, d++) {
        const tx = low(a.innerText);
        const r = tx.search(/resume|résumé|\bcv\b|curriculum/), c = tx.search(/cover/);
        if (r < 0 && c < 0) continue;
        if (/autofill|import/.test(tx) && tx.length < 300) break;
        if ((c >= 0 && (r < 0 || c < r) ? "cover" : "resume") === kind) return b;
        break;
      }
    }
    return null;
  }
  globalThis.__jobDeskUploadButton = uploadButton;

  // What a typeahead dropdown currently shows as chosen.
  function selectedText(el) {
    const box = el.closest('[class*="container"], [class*="Container"]');
    const v = box && box.querySelector('[class*="single-value"], [class*="singleValue"], [class*="multi-value"], [class*="multiValue"]');
    return v ? norm(v.innerText) : "";
  }

  // Second pass, for dropdowns the page component didn't take: open and click.
  globalThis.__jobDeskCustom = async items => {
    const out = { filled: [], needs: [] };
    for (const it of items) {
      const el = document.querySelector(it.sel);
      if (!el) continue;
      const ok = await chooseCustom(el, it.key, it.value);
      if (ok) { mark(el, true); out.filled.push(it.label); } else if (it.required) { mark(el, false); out.needs.push(it.label); }
    }
    return out;
  };

  function hasValue(el) {
    if (el.tagName === "SELECT") return el.selectedIndex > 0 && !!el.value;
    if (el.tagName === "BUTTON") return !/select|choose|^\s*$/i.test(el.innerText || "");
    return !!el.value;
  }

  function markFile(input, ok) {
    const box = input.closest("[class*='upload'], [class*='Upload'], [class*='file'], .field, label") || input.parentElement;
    if (box) { box.style.outline = ok ? "2px solid #2f9e6b" : "3px solid #e5484d"; box.style.outlineOffset = "2px"; }
  }

  function banner(filled, needs) {
    // In a shadow root, so the page's own CSS can't restyle or overlap it.
    let host = document.getElementById("jobdesk-banner");
    if (!host) {
      host = document.createElement("div");
      host.id = "jobdesk-banner";
      host.style.cssText = "all:initial;position:fixed;z-index:2147483647;right:16px;bottom:16px";
      host.attachShadow({ mode: "open" });
      document.documentElement.appendChild(host);
    }
    const root = host.shadowRoot;
    root.innerHTML = "";
    const b = document.createElement("div");
    b.setAttribute("role", "status");
    b.style.cssText = "display:block;box-sizing:border-box;max-width:340px;background:#14213d;color:#fff;font:14px/1.45 system-ui,'Segoe UI',sans-serif;text-align:left;padding:12px 14px;border-radius:10px;box-shadow:0 6px 24px rgba(20,33,61,.35)";
    root.appendChild(b);
    const t = document.createElement("div");
    t.textContent = `Job Desk filled ${filled} field${filled === 1 ? "" : "s"}` + (needs ? `. ${needs} still need${needs === 1 ? "s" : ""} you (outlined in red).` : ".");
    const s = document.createElement("div");
    s.style.cssText = "opacity:.8;margin-top:4px";
    s.textContent = "Check every answer, then press Submit yourself. On multi-page forms, fill again after each Next.";
    const x = document.createElement("button");
    x.textContent = "Close";
    x.style.cssText = "margin-top:8px;background:#fff;color:#14213d;border:0;border-radius:6px;padding:4px 10px;font:inherit;cursor:pointer";
    x.onclick = () => host.remove();
    b.append(t, s, x);
  }

  const STATES = { AL: "Alabama", AK: "Alaska", AZ: "Arizona", AR: "Arkansas", CA: "California", CO: "Colorado", CT: "Connecticut", DE: "Delaware", DC: "District of Columbia", FL: "Florida", GA: "Georgia", HI: "Hawaii", ID: "Idaho", IL: "Illinois", IN: "Indiana", IA: "Iowa", KS: "Kansas", KY: "Kentucky", LA: "Louisiana", ME: "Maine", MD: "Maryland", MA: "Massachusetts", MI: "Michigan", MN: "Minnesota", MS: "Mississippi", MO: "Missouri", MT: "Montana", NE: "Nebraska", NV: "Nevada", NH: "New Hampshire", NJ: "New Jersey", NM: "New Mexico", NY: "New York", NC: "North Carolina", ND: "North Dakota", OH: "Ohio", OK: "Oklahoma", OR: "Oregon", PA: "Pennsylvania", RI: "Rhode Island", SC: "South Carolina", SD: "South Dakota", TN: "Tennessee", TX: "Texas", UT: "Utah", VT: "Vermont", VA: "Virginia", WA: "Washington", WV: "West Virginia", WI: "Wisconsin", WY: "Wyoming" };

  globalThis.__jobDeskFill = fill;
  globalThis.__jobDeskBanner = banner;
})();
