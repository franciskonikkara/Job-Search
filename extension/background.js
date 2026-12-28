// The extension's worker: reads the job on the page, saves it to Job Desk,
// links the employer's application tab to the job you saved on Jobright or
// LinkedIn, and runs the form filler with that job's tailored files.
import { get, DEFAULTS } from "./lib/store.js";

// ---- Which tracked job a tab belongs to ---------------------------------------
// Saving a job remembers its tab; a tab opened from it (Jobright's Apply Now)
// inherits the link, so the application page knows which job it is.
async function links() {
  return (await chrome.storage.session.get("links")).links || {};
}
async function link(tabId, pickId) {
  const l = await links();
  l[tabId] = pickId;
  await chrome.storage.session.set({ links: l });
}
chrome.tabs.onCreated.addListener(async tab => {
  if (!tab.openerTabId) return;
  const l = await links();
  if (l[tab.openerTabId]) await link(tab.id, l[tab.openerTabId]);
});
chrome.tabs.onRemoved.addListener(async id => {
  const l = await links();
  if (l[id]) { delete l[id]; await chrome.storage.session.set({ links: l }); }
});

// ---- Job Desk -------------------------------------------------------------------
async function jobDesk(path, settings, init = {}) {
  return fetch(`${settings.jobDeskUrl}${path}`, { signal: AbortSignal.timeout(init.timeout || 4000), ...init });
}

async function jobDeskFor(tab, settings, pageUrls = []) {
  if (!settings.jobDesk || !/^https?:/.test(tab.url || "")) return null;
  try {
    const linked = (await links())[tab.id];
    for (const u of [tab.url, ...pageUrls]) {
      const r = await jobDesk(`/api/extension/match?url=${encodeURIComponent(u)}`, settings);
      if (r.ok) return { connected: true, match: await r.json() };
      if (r.status !== 404) return { connected: false };
    }
    if (linked) {
      const r = await jobDesk(`/api/extension/match?pick_id=${linked}`, settings);
      if (r.ok) return { connected: true, match: await r.json(), linked: true };
    }
    return { connected: true, match: null };
  } catch (_) {
    return { connected: false };
  }
}

// ---- Reading the page -----------------------------------------------------------
async function readPage(tab) {
  try {
    const results = await chrome.scripting.executeScript({ target: { tabId: tab.id, allFrames: true }, files: ["reader.js"] });
    const found = results.map(r => r.result).filter(Boolean);
    if (!found.length) return null;
    found.sort((a, b) => b.confidence - a.confidence || (b.description || "").length - (a.description || "").length);
    const best = { ...found[0] };
    best.hasForm = found.some(f => f.hasForm);
    best.frameUrls = found.map(f => f.url);
    return best;
  } catch (e) {
    return { error: String(e && e.message || e) };
  }
}

export async function status(tab) {
  const { profile, resumeFile, settings = DEFAULTS.settings } = await get(["profile", "resumeFile", "settings"]);
  const page = await readPage(tab);
  const jd = await jobDeskFor(tab, settings, page && page.frameUrls ? page.frameUrls.slice(1) : []);
  return {
    hasProfile: !!(profile && (profile.email || profile.first_name)),
    name: profile ? [profile.first_name, profile.last_name].filter(Boolean).join(" ") : "",
    resume: resumeFile ? resumeFile.name : null,
    page,
    jobDesk: jd,
    allSites: await chrome.permissions.contains({ origins: ["https://*/*", "http://*/*"] }),
  };
}

async function capture(tab) {
  const { settings = DEFAULTS.settings } = await get(["settings"]);
  const page = await readPage(tab);
  if (!page || page.error) throw new Error("Couldn't read this page.");
  if (!page.title || !page.company) throw new Error("Couldn't find the job title and company on this page.");
  const r = await jobDesk("/api/capture", settings, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ url: page.url, title: page.title, company: page.company,
      location: page.location || null, description: page.description || null }),
  });
  if (!r.ok) throw new Error(`Job Desk answered ${r.status}: ${(await r.json().catch(() => ({}))).detail || ""}`);
  const saved = await r.json();
  await link(tab.id, saved.id);
  return saved;
}

function mergeProfile(own, jd) {
  const a = jd.answers || {};
  const loc = (jd.location || "").match(/^(.+?),\s*([A-Z]{2})\b/);
  const from = {
    first_name: jd.first_name, last_name: jd.last_name, email: jd.email, phone: jd.phone,
    location: jd.location, linkedin_url: jd.linkedin_url, github_url: jd.github_url, website: jd.website,
    current_company: jd.current_company, current_title: jd.current_title, school: jd.school,
    degree: jd.degree, graduation: jd.graduation,
    authorized_to_work_us: jd.authorized_to_work_us, requires_sponsorship: jd.requires_sponsorship,
    how_did_you_hear: a.how_did_you_hear, willing_to_relocate: a.willing_to_relocate,
    salary_expectation: a.salary_expectation, earliest_start: a.earliest_start,
    city: loc && loc[1], state: loc && loc[2], country: loc ? "United States" : null,
    degree_level: /master|m\.?\s?eng|m\.?\s?s\b/i.test(jd.degree || "") ? "Master's" : /bachelor/i.test(jd.degree || "") ? "Bachelor's" : null,
    previously_employed: "No", over_18: "Yes",
  };
  const out = { ...own };
  for (const [k, v] of Object.entries(from)) if (v && !out[k]) out[k] = v;
  return out;
}

async function fill(tab) {
  const { profile = {}, resumeFile = null, settings = DEFAULTS.settings } = await get(["profile", "resumeFile", "settings"]);
  const jd = await jobDeskFor(tab, settings);
  const m = jd && jd.match;
  // Resume to attach: the tailored one for this job, else the file you gave
  // the extension, else your master resume from Job Desk.
  let master = null;
  if (!(m && m.resume) && !resumeFile && jd && jd.connected) {
    try {
      const r = await jobDesk("/api/extension/master", settings);
      if (r.ok) master = await r.json();
    } catch (_) { /* fill without a file */ }
  }
  // Anything the extension's own profile is missing comes from Job Desk's.
  let filledProfile = profile;
  if (jd && jd.connected) {
    try {
      const r = await jobDesk("/api/profile", settings);
      if (r.ok) filledProfile = mergeProfile(profile, await r.json());
    } catch (_) { /* use what we have */ }
  }
  const data = {
    profile: filledProfile,
    resume: (m && m.resume) || resumeFile || master,
    cover_letter: (m && m.cover_letter) || profile.cover_letter || "",
    answers: m ? Object.entries(m.answers || {}).map(([q, a]) => ({ q, a })) : [],
  };
  const target = { tabId: tab.id, allFrames: true };
  await chrome.scripting.executeScript({ target, files: ["fill.js"] });
  const results = await chrome.scripting.executeScript({
    target, func: d => globalThis.__jobDeskFill(d), args: [data],
  });
  const out = { resume: data.resume ? data.resume.name : null, filled: 0, needs: [], frames: 0, tailored: m ? `${m.company}: ${m.title}` : null, pickId: m ? m.pick_id : null };
  for (const r of results) {
    if (!r.result) continue;
    out.frames++;
    out.filled += r.result.filled;
    out.needs.push(...r.result.needs);
    const selects = r.result.selects || [];
    if (selects.length) {
      // React-Select dropdowns ignore synthetic clicks; choose through the component.
      const [rs] = await chrome.scripting.executeScript({
        target: { tabId: tab.id, frameIds: [r.frameId] }, world: "MAIN", func: reactSelect, args: [selects],
      }).catch(() => [{ result: [] }]);
      const res = (rs && rs.result) || [];
      const rest = [];
      selects.forEach((it, i) => {
        if (res[i] === true) out.filled++;
        else if (res[i] === false) { if (it.required) out.needs.push(it.label); }
        else rest.push(it);
      });
      if (rest.length) {
        const [c] = await chrome.scripting.executeScript({
          target: { tabId: tab.id, frameIds: [r.frameId] }, func: items => globalThis.__jobDeskCustom(items), args: [rest],
        }).catch(() => [{}]);
        if (c && c.result) { out.filled += c.result.filled.length; out.needs.push(...c.result.needs); }
      }
    }
    for (const kind of r.result.pending || []) {
      const file = kind === "resume" ? data.resume
        : { name: "Cover_Letter.txt", type: "text/plain", b64: btoa(unescape(encodeURIComponent(data.cover_letter))) };
      const [res] = await chrome.scripting.executeScript({
        target: { tabId: tab.id, frameIds: [r.frameId] }, world: "MAIN",
        func: attachViaButton, args: [file, kind],
      }).catch(() => [{}]);
      if (res && res.result) out.filled++;
      else out.needs.push(`${kind} upload`);
    }
  }
  // One summary on the page itself, even when the form sits in a frame.
  await chrome.scripting.executeScript({
    target: { tabId: tab.id, frameIds: [0] },
    func: (f, n) => globalThis.__jobDeskBanner && globalThis.__jobDeskBanner(f, n),
    args: [out.filled, out.needs.length],
  }).catch(() => {});
  return out;
}

// Runs in the page itself. For each dropdown, finds the React-Select
// component behind it and chooses the matching option. Returns true (chosen),
// false (React-Select, but no option fits) or null (not React-Select).
async function reactSelect(items) {
  const DECLINE = /decline|don't wish|do not wish|dont wish|prefer not|not to answer|not to disclose|choose not|not want to|don't want to|rather not/;
  const low = s => String(s || "").replace(/\s+/g, " ").trim().toLowerCase();
  const yearsOk = (t, n) => {
    t = low(t).replace(/–|—/g, "-");
    const nums = (t.match(/\d+(\.\d+)?/g) || []).map(Number);
    if (!nums.length) return false;
    if (/less than|under|fewer|</.test(t)) return n < nums[0];
    if (/\+|or more|more than|over|above/.test(t)) return n >= nums[0];
    return nums.length >= 2 ? n >= nums[0] && n <= nums[1] : n === nums[0];
  };
  const fits = (label, w) => {
    const o = low(label);
    if (w === "__decline__") return DECLINE.test(o);
    w = low(w);
    if (w === "yes" || w === "no") return o === w || o.startsWith(w + ",") || o.startsWith(w + " ") || o.startsWith(w + ".");
    return o === w || (w.length > 2 && (o.includes(w) || (o.length > 3 && w.includes(o))));
  };
  const out = [];
  for (const it of items) {
    out.push(await one(it));
    // Let the form re-render before the next one: some forms reset a
    // dropdown that changes while another is still updating.
    await new Promise(r => setTimeout(r, 250));
  }
  return out;

  async function one(it) {
    const el = document.querySelector(it.sel);
    if (!el) return null;
    const fk = Object.keys(el).find(k => k.startsWith("__reactFiber"));
    let f = fk && el[fk], inst = null;
    for (let i = 0; f && i < 60; i++, f = f.return) {
      if (f.stateNode && typeof f.stateNode.selectOption === "function" && f.stateNode.props) { inst = f.stateNode; break; }
    }
    if (!inst) return null;
    const label = o => (inst.props.getOptionLabel ? inst.props.getOptionLabel(o) : o.label) || "";
    let opts = (inst.props.options || []).flatMap(o => o.options || [o]);
    if (!opts.length && typeof inst.handleInputChange === "function") {
      // Options load as you type (city search): type the shortest wording and wait.
      const typed = [...it.wants].filter(w => w !== "__decline__").sort((a, b) => a.length - b.length)[0];
      if (!typed) return null;
      inst.handleInputChange({ currentTarget: { value: typed }, target: { value: typed } });
      for (let i = 0; i < 30 && !opts.length; i++) {
        await new Promise(r => setTimeout(r, 150));
        opts = (inst.props.options || []).flatMap(o => o.options || [o]);
        if (!opts.length && inst.state && inst.state.loadedOptions) opts = inst.state.loadedOptions;
        if (!opts.length) {
          // Async wrappers keep loaded options on a parent component.
          let g = el[fk];
          for (let j = 0; g && j < 60 && !opts.length; j++, g = g.return) {
            const st = g.memoizedProps && g.memoizedProps.options;
            if (Array.isArray(st) && st.length) opts = st;
          }
        }
      }
      if (!opts.length) return null;
    }
    if (!opts.length) return null;
    let pick = it.years != null && !isNaN(it.years) ? opts.find(o => yearsOk(label(o), it.years)) : null;
    for (const w of it.wants) { if (pick) break; pick = opts.find(o => fits(label(o), w)); }
    if (!pick && (it.key === "location" || it.key === "city")) {
      const city = low(String(it.value).split(",")[0]);
      pick = opts.find(o => low(label(o)).startsWith(city));
    }
    if (!pick) return false;
    inst.selectOption(pick);
    const box = el.closest('[class*="control"]') || el;
    box.style.outline = "2px solid #2f9e6b"; box.style.outlineOffset = "2px";
    return true;
  }
}

// Runs in the page itself. Clicks the section's Attach button, and when the
// page asks the browser for a file, hands it ours instead of opening the
// file dialog. Restores everything right after.
async function attachViaButton(f, kind) {
  const norm = s => (s || "").replace(/\s+/g, " ").trim().toLowerCase();
  let button = null;
  for (const b of document.querySelectorAll('button, [role="button"], a')) {
    const t = norm(b.innerText || b.getAttribute("aria-label"));
    if (!/^(attach|upload|browse|choose file|select file|add file)/.test(t) || !(b.offsetWidth || b.offsetHeight)) continue;
    let k = null;
    for (let a = b.parentElement, d = 0; a && d < 6 && !k; a = a.parentElement, d++) {
      const tx = norm(a.innerText);
      const r = tx.search(/resume|résumé|\bcv\b|curriculum/), c = tx.search(/cover/);
      if (r < 0 && c < 0) continue;
      k = /autofill|import/.test(tx) && tx.length < 300 ? "skip" : c >= 0 && (r < 0 || c < r) ? "cover" : "resume";
    }
    if (k === kind) { button = b; break; }
  }
  if (!button) return false;
  const bin = atob(f.b64), bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  const file = new File([bytes], f.name, { type: f.type || "application/octet-stream" });
  const P = HTMLInputElement.prototype, click = P.click, pick = P.showPicker;
  let used = false;
  const hook = function (...args) {
    if (this.type !== "file" || used) return click.apply(this, args);
    used = true;
    const dt = new DataTransfer();
    dt.items.add(file);
    this.files = dt.files;
    this.dispatchEvent(new Event("input", { bubbles: true }));
    this.dispatchEvent(new Event("change", { bubbles: true }));
  };
  P.click = hook;
  if (pick) P.showPicker = hook;
  try {
    button.click();
    for (let i = 0; i < 15 && !used; i++) await new Promise(r => setTimeout(r, 100));
  } finally {
    P.click = click;
    if (pick) P.showPicker = pick;
  }
  return used;
}

// ---- "Autofill application" on the Job Desk dashboard ------------------------------
// Opens the application in a new tab next to the dashboard (your own browser
// profile), links it to the job, and fills it as soon as the page has loaded.
async function openAndFill(msg, from) {
  const tab = await chrome.tabs.create({ url: msg.url, openerTabId: from.id, index: from.index + 1, active: true });
  await link(tab.id, msg.pickId);
  const pending = (await chrome.storage.session.get("autofill")).autofill || {};
  pending[tab.id] = Date.now();
  await chrome.storage.session.set({ autofill: pending });
  return { ok: true, tabId: tab.id };
}

chrome.tabs.onUpdated.addListener(async (tabId, info, tab) => {
  if (info.status !== "complete") return;
  const pending = (await chrome.storage.session.get("autofill")).autofill || {};
  if (!pending[tabId]) return;
  delete pending[tabId];
  await chrome.storage.session.set({ autofill: pending });
  // Single-page forms (Ashby, Greenhouse) draw themselves after "load".
  await new Promise(r => setTimeout(r, 2500));
  try {
    const r = await fill(tab);
    await chrome.action.setBadgeBackgroundColor({ tabId, color: r.needs.length ? "#b7791f" : "#2f9e6b" });
    await chrome.action.setBadgeText({ tabId, text: String(r.filled) });
  } catch (e) {
    // Usually: the extension isn't allowed on this site yet.
    await chrome.action.setBadgeBackgroundColor({ tabId, color: "#e5484d" });
    await chrome.action.setBadgeText({ tabId, text: "!" });
    await chrome.action.setTitle({ tabId, title: "Job Desk couldn't fill this page. Click to see why (you may need to allow it on all sites)." });
  }
});

chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  (async () => {
    if (msg.type === "open-autofill") {
      // Only from the Job Desk dashboard itself.
      if (!sender.tab || !/^http:\/\/(127\.0\.0\.1|localhost):8000\//.test(sender.url || "")) return { error: "Not from Job Desk." };
      return openAndFill(msg, sender.tab);
    }
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab) return { error: "No active tab." };
    if (msg.type === "status") return status(tab);
    if (msg.type === "fill") return fill(tab);
    if (msg.type === "capture") return capture(tab);
    if (msg.type === "tailor" || msg.type === "tailor-status") {
      const { settings = DEFAULTS.settings } = await get(["settings"]);
      let pickId = msg.pickId;
      if (!pickId && msg.type === "tailor") pickId = (await capture(tab)).id;
      if (!pickId) return { status: "none" };
      const r = await jobDesk(`/api/picks/${pickId}/tailor`, settings, msg.type === "tailor" ? { method: "POST" } : {});
      if (!r.ok) return { error: `Job Desk answered ${r.status}` };
      return { ...(await r.json()), pickId };
    }
    if (msg.type === "resume") {
      const { settings = DEFAULTS.settings } = await get(["settings"]);
      const r = await jobDesk(`/api/extension/match?pick_id=${msg.pickId}`, settings, { timeout: 8000 });
      if (!r.ok) return { error: "No tailored resume yet." };
      const m = await r.json();
      return m.resume ? { resume: m.resume, ats: m.ats_after } : { error: "No tailored resume yet." };
    }
    if (msg.type === "applied") {
      const { settings = DEFAULTS.settings } = await get(["settings"]);
      // Not tracked yet: save it first, so the application is logged against the job.
      const pickId = msg.pickId || (await capture(tab)).id;
      const r = await jobDesk(`/api/picks/${pickId}/status`, settings, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: "applied", note: `Applied at ${tab.url}` }),
      });
      return r.ok ? { ok: true, pickId } : { error: `Job Desk answered ${r.status}` };
    }
    return { error: "Unknown request." };
  })().then(reply, e => reply({ error: String(e && e.message || e) }));
  return true;
});

chrome.commands.onCommand.addListener(async cmd => {
  if (cmd !== "fill-form") return;
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (tab) fill(tab).catch(e => console.warn("Job Desk fill failed:", e));
});

chrome.runtime.onInstalled.addListener(d => {
  if (d.reason === "install") chrome.runtime.openOptionsPage();
});
