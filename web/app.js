// Job Desk: the daily review screen. Plain JS, no build step.
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const view = $("#view");
let state = { tab: "today", today: null, selected: null, filter: "open", detail: null };

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const text = await r.text();
  const data = text ? JSON.parse(text) : null;
  if (!r.ok) throw new Error((data && data.detail) || r.statusText);
  return data;
}
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.remove("show"), msg.length > 90 ? 15000 : 3500);
}
const fmtDay = d => new Date(d + "T12:00:00").toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" });

// ---- Tabs ------------------------------------------------------------------------
document.querySelectorAll(".tabs button").forEach(b => b.addEventListener("click", () => show(b.dataset.tab)));
function show(tab) {
  state.tab = tab;
  document.querySelectorAll(".tabs button").forEach(b => b.setAttribute("aria-selected", b.dataset.tab === tab));
  ({ today: renderToday, emails: renderEmails, applications: renderApps, activity: renderActivity, settings: renderSettings })[tab]();
}
async function refreshDraftCount() {
  try { const s = await api("/api/status"); $("#draft-count").textContent = s.counts.drafts || ""; } catch (e) { /* ignore */ }
}

// ---- Today -----------------------------------------------------------------------
const OPEN = p => p.status === "new" || p.status === "tailored";
const FILTERS = {
  open: ["To review", OPEN],
  tailored: ["Tailored", p => p.status === "tailored"],
  startup: ["Startups", p => p.bucket === "startup"],
  applied: ["Applied", p => p.status === "applied"],
  skipped: ["Skipped", p => p.status === "skipped"],
  all: ["All", () => true],
};

async function renderToday(day) {
  view.innerHTML = `<div class="empty">Loading today's list…</div>`;
  const d = await api("/api/today" + (day ? `?day=${day}` : ""));
  state.today = d;
  const picks = d.picks;
  const su = picks.filter(p => p.bucket === "startup").length;
  const reg = picks.length - su;
  const wantSu = Math.round(d.target * d.startup_share);
  const days = d.days.map(x => `<option value="${x}" ${x === d.day ? "selected" : ""}>${fmtDay(x)}</option>`).join("");
  view.innerHTML = `
    <section class="dayhead">
      <div>
        <h2>${picks.length ? `${picks.length} jobs for ${fmtDay(d.day)}` : "No list yet"}</h2>
        <div class="sub">${picks.filter(OPEN).length} to review · ${picks.filter(p => p.status === "applied").length} applied
          ${d.days.length > 1 ? ` · <label>Day <select id="day">${days}</select></label>` : ""}</div>
      </div>
      <div class="actions">
        <button class="btn" data-run="find" title="Search every source, then rebuild the list (a few minutes)">Find new jobs</button>
        <button class="btn" data-run="rank" title="Rebuild today's list from jobs already found">Rebuild list</button>
        <button class="btn" data-run="contacts" title="Find recruiters and hiring managers for today's companies">Find people</button>
        <button class="btn primary" data-run="tailor" title="Claude tailors resumes, answers and emails (runs in the background)">Tailor with Claude</button>
        <button class="btn" data-run="finish" title="Load Claude's work, draft follow-ups, check replies, update Excel">Load results</button>
      </div>
      ${picks.length ? `<div class="split" aria-label="List mix">
        <div class="bar"><span class="reg" style="width:${reg / d.target * 100}%"></span><span class="su" style="width:${su / d.target * 100}%"></span></div>
        <div class="legend"><span><b>${reg}</b> regular employers (target ${d.target - wantSu})</span>
          <span class="su"><b>${su}</b> startups and unicorns (target ${wantSu})</span></div></div>` : ""}
      ${d.note ? `<div class="note">${esc(d.note)}</div>` : ""}
    </section>
    ${picks.length ? `<div class="desk"><div class="queue" id="queue"></div><article class="detail" id="detail"></article></div>`
      : `<div class="panel empty">Click <b>Find new jobs</b> to search every source and build today's list.</div>`}`;
  view.querySelectorAll("[data-run]").forEach(b => b.addEventListener("click", () => runStep(b.dataset.run, b)));
  const sel = $("#day");
  if (sel) sel.addEventListener("change", () => renderToday(sel.value));
  if (!picks.length) return;
  renderQueue();
  const first = picks.find(p => p.id === state.selected) || picks.find(FILTERS[state.filter][1]) || picks[0];
  select(first.id);
}

function renderQueue() {
  const q = $("#queue");
  if (!q) return;
  const picks = state.today.picks;
  const keep = FILTERS[state.filter][1];
  const row = p => {
    const c = p.company, chips = [];
    if (c.startup) chips.push(`<span class="chip su">${esc(c.startup)}</span>`);
    if (c.h1b_score >= 30) chips.push(`<span class="chip">H-1B ${c.h1b_score}</span>`);
    if (c.everify === "Open") chips.push(`<span class="chip">E-Verify</span>`);
    if (p.fit_label === "Apply") chips.push(`<span class="chip go">Apply</span>`);
    if (p.fit_label === "Skip") chips.push(`<span class="chip stop">Fit: skip</span>`);
    if (p.status === "tailored") chips.push(`<span class="chip go">Tailored</span>`);
    if (!p.job.has_description) chips.push(`<span class="chip warn">No description</span>`);
    if (p.injection) chips.push(`<span class="chip stop">AI-trap text</span>`);
    const done = p.status === "applied" || p.status === "skipped";
    return `<button class="row ${p.bucket === "startup" ? "startup" : ""} ${done ? "done" : ""}" data-id="${p.id}"
        aria-current="${p.id === state.selected}">
      <span class="rank">${p.rank}</span>
      <span><span class="t">${esc(p.job.title)}</span><br><span class="co">${esc(c.name)}</span>
        <span class="chips">${chips.join("")}</span></span>
      <span class="score" title="Score out of 100">${p.score}</span></button>`;
  };
  const shown = picks.filter(keep);
  const reg = shown.filter(p => p.bucket !== "startup"), su = shown.filter(p => p.bucket === "startup");
  q.innerHTML = `<div class="filters" role="group" aria-label="Filter">${Object.entries(FILTERS).map(([k, [label, f]]) =>
      `<button data-f="${k}" aria-pressed="${k === state.filter}">${label} ${picks.filter(f).length}</button>`).join("")}</div>
    ${reg.length ? `<div class="group">Regular employers</div>${reg.map(row).join("")}` : ""}
    ${su.length ? `<div class="group">Startups and unicorns</div>${su.map(row).join("")}` : ""}
    ${shown.length ? "" : `<div class="empty">Nothing here.</div>`}
    <div class="keys"><kbd>j</kbd>/<kbd>k</kbd> move · <kbd>a</kbd> applied · <kbd>s</kbd> skip · <kbd>f</kbd> autofill</div>`;
  q.querySelectorAll(".row").forEach(b => b.addEventListener("click", () => select(+b.dataset.id)));
  q.querySelectorAll("[data-f]").forEach(b => b.addEventListener("click", () => { state.filter = b.dataset.f; renderQueue(); }));
}

async function select(id) {
  state.selected = id;
  document.querySelectorAll(".row").forEach(r => r.setAttribute("aria-current", +r.dataset.id === id));
  const cur = document.querySelector(`.row[data-id="${id}"]`), q = $("#queue");
  if (cur && q) {  // scroll only the list, never the page
    const r = cur.getBoundingClientRect(), qr = q.getBoundingClientRect();
    if (r.top < qr.top + 44) q.scrollTop += r.top - qr.top - 44;
    else if (r.bottom > qr.bottom) q.scrollTop += r.bottom - qr.bottom;
  }
  const p = await api(`/api/picks/${id}`);
  state.detail = p;
  renderDetail(p);
}

function fitTable(fit) {
  if (!fit || !fit.dims || !Object.keys(fit.dims).length) return "";
  const rows = Object.entries(fit.dims).map(([k, d]) => `<tr><th>${esc(k)}</th><td><b>${esc(d.label)}</b>${d.evidence && !d.verified ? " <span class='chip warn'>quote not found in posting</span>" : ""}
      ${d.evidence ? `<div class="quote">“${esc(d.evidence)}”</div>` : ""}${d.note ? `<div>${esc(d.note)}</div>` : ""}</td></tr>`).join("");
  return `<table class="fit"><tbody>${rows}</tbody></table>`;
}

function renderDetail(p) {
  const el = $("#detail");
  const c = p.company, j = p.job;
  el.className = "detail" + (p.bucket === "startup" ? " startup" : "");
  const checks = (p.checks || []).filter(x => x.level === "error");
  const twin = (p.checks || []).filter(x => /^AI Twin:/.test(x.message || ""));
  const answers = Object.entries(p.answers || {});
  const people = p.contacts.map(person => {
    const mail = p.emails.find(e => e.contact.id === person.id);
    return `<div class="person">
      <div class="who"><b>${esc(person.name)}</b><span>${esc(person.title || person.role)} · ${esc(person.role.replace("_", " "))}${person.email ? " · " + esc(person.email) : ""}${person.confidence ? ` (${person.confidence}% sure)` : ""}</span></div>
      <div class="links">${person.linkedin_url ? `<a href="${esc(person.linkedin_url)}" target="_blank" rel="noopener">LinkedIn</a>` : ""}</div>
      ${mail ? draftBlock(mail, person) : ""}</div>`;
  }).join("");
  el.innerHTML = `
    <h2>${esc(j.title)}</h2>
    <div class="where">${esc(c.name)}${j.location ? " · " + esc(j.location) : ""}${c.startup ? ` · <span class="chip su">${esc(c.startup)}</span>` : ""}</div>
    <div class="bar-actions">
      <a class="btn" href="${esc(j.url)}" target="_blank" rel="noopener">Open posting</a>
      <button class="btn primary" id="autofill" title="Opens the application in a new tab of this browser and fills it in. You press Submit.">Autofill application</button>
      ${p.has_resume ? `<a class="btn" href="/api/picks/${p.id}/resume">Download resume</a>` : ""}
      <button class="btn go" id="applied" ${p.status === "applied" ? "disabled" : ""}>${p.status === "applied" ? "Applied" : "Mark applied"}</button>
      <button class="btn stop" id="skip" ${p.status === "skipped" ? "disabled" : ""}>${p.status === "skipped" ? "Skipped" : "Skip"}</button>
      ${p.status === "applied" || p.status === "skipped" ? `<button class="btn" id="undo">Undo</button>` : ""}
    </div>
    ${p.injection ? `<div class="alert stop">This posting contains text aimed at AI tools. It was ignored when tailoring: ${esc(p.injection)}</div>` : ""}
    ${twin.length ? `<div class="alert"><b>Reviewed by your AI Twin.</b><br>${twin.map(x => esc(x.message.replace(/^AI Twin:\s*/, ""))).join("<br>")}</div>` : ""}
    ${checks.length ? `<div class="alert stop"><b>Check the tailored resume before using it:</b><br>${checks.map(x => esc(x.message)).join("<br>")}</div>` : ""}
    <div class="section"><div class="facts">
      <div class="fact"><div class="k">Score</div><div class="v">${p.score}</div></div>
      <div class="fact"><div class="k">Fit verdict</div><div class="v">${esc(p.fit_label || "Not yet")}</div></div>
      <div class="fact"><div class="k">Resume match</div><div class="v ${p.ats_after > p.ats_before ? "up" : ""}">${p.ats_before ?? "–"}${p.ats_after != null ? " → " + p.ats_after : ""}</div></div>
      <div class="fact"><div class="k">H-1B history</div><div class="v">${c.h1b_score ? `${c.h1b_score}` : "None"}</div></div>
      <div class="fact"><div class="k">E-Verify</div><div class="v">${esc(c.everify || "Not found")}</div></div>
    </div><p class="why">${esc(p.reasons)}</p>
    ${p.fit && p.fit.summary ? `<p>${esc(p.fit.summary)}</p>` : ""}${fitTable(p.fit)}</div>
    <div class="section"><h3>People to contact</h3>
      ${people || `<p class="why">No one found yet. Use the links below, then add someone you find.</p>`}
      <div class="links" style="margin-top:8px">${p.search_links.map(l => `<a href="${esc(l.url)}" target="_blank" rel="noopener">${esc(l.label)}</a>`).join("")}</div>
      <details><summary>Add a person</summary>
        <form class="add" id="addp"><input name="name" placeholder="Name" required><input name="title" placeholder="Title">
          <select name="role"><option value="recruiter">Recruiter</option><option value="hiring_manager">Hiring manager</option><option value="team">Team member</option></select>
          <input name="email" type="email" placeholder="Work email (optional)"><input name="linkedin_url" placeholder="LinkedIn URL (optional)">
          <button class="btn" type="submit">Add and draft a message</button></form></details>
      <p><button class="btn small" id="findp">Search for people at ${esc(c.name)}</button></p></div>
    ${answers.length ? `<div class="section"><h3>Drafted answers</h3><dl class="qa">${answers.map(([q, a]) => `<dt>${esc(q)}</dt><dd>${esc(a)}</dd>`).join("")}</dl></div>` : ""}
    ${p.resume_md ? `<div class="section"><details><summary>Tailored resume</summary><pre class="text">${esc(p.resume_md)}</pre></details>
      ${p.cover_letter ? `<details><summary>Cover letter</summary><pre class="text">${esc(p.cover_letter)}</pre></details>` : ""}</div>` : ""}
    <div class="section"><details ${j.has_description ? "" : "open"}><summary>Job description</summary>
      ${j.description ? `<pre class="text">${esc(j.description)}</pre>` : ""}
      ${j.has_description ? "" : `<p class="why">This listing came without a description. Paste it here so tailoring and the fit check use the real posting.</p>
        <textarea id="desc" class="form" style="width:100%;min-height:160px"></textarea><p><button class="btn" id="savedesc">Save description</button></p>`}
    </details></div>`;
  $("#autofill").onclick = async () => {
    // With the Job Desk Autofill extension: a new tab in this browser (your
    // profile and sign-ins), filled by the extension. Without it: the old
    // separate automated browser window.
    if (document.documentElement.dataset.jobdeskExtension) {
      window.postMessage({ source: "jobdesk-page", type: "open-autofill", pickId: p.id, url: p.job.apply_url || p.job.url }, location.origin);
      toast("Opening the application in a new tab. The extension fills it in; review it and press Submit yourself.");
      return;
    }
    await api(`/api/picks/${p.id}/autofill`, { method: "POST" });
    toast("The Job Desk extension isn't installed, so a separate browser window is opening with the form filled in. Install the extension (see Settings) to use your own browser instead.");
  };
  $("#applied").onclick = () => setStatus(p.id, "applied");
  $("#skip").onclick = () => setStatus(p.id, "skipped");
  if ($("#undo")) $("#undo").onclick = () => setStatus(p.id, p.resume_md ? "tailored" : "new");
  $("#findp").onclick = async () => {
    try { await api(`/api/companies/${c.id}/contacts?refresh=true`, { method: "POST" }); toast("Search finished"); select(p.id); }
    catch (e) { toast(e.message); }
  };
  $("#addp").onsubmit = async ev => {
    ev.preventDefault();
    const f = Object.fromEntries(new FormData(ev.target));
    try { await api("/api/contacts", { method: "POST", body: JSON.stringify({ ...f, company_id: c.id, pick_id: p.id }) }); toast(`Added ${f.name} with a draft message`); select(p.id); refreshDraftCount(); }
    catch (e) { toast(e.message); }
  };
  if ($("#savedesc")) $("#savedesc").onclick = async () => {
    try { const r = await api(`/api/picks/${p.id}/description`, { method: "PUT", body: JSON.stringify({ description: $("#desc").value }) }); renderDetail(r); toast("Description saved"); }
    catch (e) { toast(e.message); }
  };
  wireDrafts(el, () => select(p.id));
}

function draftBlock(m, person) {
  const sent = m.status === "sent", skipped = m.status === "skipped";
  const isNote = m.kind === "linkedin_note";
  const mailto = person.email ? `mailto:${encodeURIComponent(person.email)}?subject=${encodeURIComponent(m.subject)}&body=${encodeURIComponent(m.body)}` : "";
  return `<div class="draft" data-email="${m.id}">
    ${isNote ? "" : `<input value="${esc(m.subject)}" data-f="subject" aria-label="Subject" ${sent ? "disabled" : ""}>`}
    <textarea data-f="body" aria-label="Message" ${sent ? "disabled" : ""}>${esc(m.body)}</textarea>
    <div class="row-actions">
      ${sent ? `<span class="sent">Sent ${esc((m.sent_at || "").slice(0, 10))}</span>` : skipped ? `<span class="state">Skipped</span> <button class="btn small" data-a="restore">Restore</button>` : isNote ? `
        <button class="btn small" data-a="copy">Copy note</button>
        ${person.linkedin_url ? `<a class="btn small" href="${esc(person.linkedin_url)}" target="_blank" rel="noopener">Open LinkedIn</a>` : ""}
        <button class="btn small" data-a="mark-sent">I sent it</button><button class="btn small stop" data-a="skip">Skip</button>` : `
        <button class="btn small go" data-a="send">Send</button>
        <a class="btn small" href="${mailto}" data-a="mailto">Open in mail app</a>
        <button class="btn small" data-a="mark-sent">I sent it</button>
        <button class="btn small stop" data-a="skip">Skip</button>`}
      <span class="state">${isNote ? "LinkedIn note: send it yourself" : "Nothing is sent until you click Send"}${m.error ? " · " + esc(m.error) : ""}</span>
    </div></div>`;
}

function wireDrafts(root, after) {
  root.querySelectorAll(".draft").forEach(d => {
    const id = d.dataset.email;
    const save = async () => {
      const subject = d.querySelector('[data-f="subject"]');
      await api(`/api/emails/${id}`, { method: "PUT", body: JSON.stringify({ subject: subject ? subject.value : "LinkedIn note", body: d.querySelector('[data-f="body"]').value }) });
    };
    d.querySelectorAll('[data-f]').forEach(i => i.addEventListener("change", () => save().catch(e => toast(e.message))));
    d.querySelectorAll("[data-a]").forEach(b => b.addEventListener("click", async ev => {
      const a = b.dataset.a;
      try {
        if (a === "mailto") { await save(); return; }  // the link opens the mail app
        ev.preventDefault();
        if (a === "copy") { await navigator.clipboard.writeText(d.querySelector('[data-f="body"]').value); toast("Note copied"); return; }
        if (a === "send") {
          await save();
          const to = (d.closest(".person, .mail").querySelector(".who b, .meta b") || {}).textContent || "this person";
          if (!confirm(`Send this email to ${to} now?`)) return;
        }
        await api(`/api/emails/${id}/${a}`, { method: "POST" });
        toast({ send: "Email sent", "mark-sent": "Marked as sent", skip: "Skipped", restore: "Restored" }[a]);
        refreshDraftCount();
        after();
      } catch (e) { toast(e.message); }
    }));
  });
}

async function setStatus(id, status) {
  try {
    await api(`/api/picks/${id}/status`, { method: "POST", body: JSON.stringify({ status }) });
    const p = state.today.picks.find(x => x.id === id);
    p.status = status;
    toast(status === "applied" ? "Marked applied and added to Applications" : status === "skipped" ? "Skipped" : "Restored");
    renderQueue();
    if (status === "applied" || status === "skipped") next(1, true); else select(id);
  } catch (e) { toast(e.message); }
}

function next(step, openOnly = false) {
  const keep = FILTERS[state.filter][1];
  const list = state.today.picks.filter(p => keep(p) || p.id === state.selected);
  const i = list.findIndex(p => p.id === state.selected);
  let j = i + step;
  while (openOnly && list[j] && !OPEN(list[j])) j += step;
  if (list[j]) select(list[j].id);
  else if (openOnly) select(state.selected);
}

document.addEventListener("keydown", e => {
  if (state.tab !== "today" || !state.selected || e.target.matches("input, textarea, select") || e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === "j") next(1);
  else if (e.key === "k") next(-1);
  else if (e.key === "a") setStatus(state.selected, "applied");
  else if (e.key === "s") setStatus(state.selected, "skipped");
  else if (e.key === "f") $("#autofill") && $("#autofill").click();
});

async function runStep(step, btn) {
  btn.disabled = true;
  try {
    const r = await api(`/api/run/${step}`, { method: "POST" });
    if (step === "tailor") {
      toast("Claude is tailoring in the background. This page tells you when it's done.");
      const poll = setInterval(async () => {
        const t = (await api("/api/runs")).tailor;
        if (!t || t.status === "running" || t.status === "started") return;
        clearInterval(poll);
        btn.disabled = false;
        toast(t.result || (t.status === "error" ? "Tailoring failed; see data/logs." : "Tailoring finished."));
        if (t.status === "done" && state.tab === "today") renderToday();
      }, 5000);
      return;
    }
    toast({ find: "Searching every source. This takes a few minutes.", rank: "Rebuilding the list…", contacts: "Looking for people…", finish: "Loading Claude's work…" }[step]);
    const poll = setInterval(async () => {
      const runs = await api("/api/runs");
      const s = runs[r.started];
      if (!s || s.status === "running") return;
      clearInterval(poll);
      btn.disabled = false;
      if (s.status === "error") toast(`Failed: ${s.result}`);
      else { toast("Done"); refreshDraftCount(); if (state.tab === "today") renderToday(); }
    }, 3000);
  } catch (e) { toast(e.message); btn.disabled = false; }
}

// ---- Emails ------------------------------------------------------------------------
async function renderEmails(status = "draft") {
  const list = await api(`/api/emails?status=${status}`);
  const tabs = ["draft", "sent", "skipped", "all"].map(s => `<button data-s="${s}" aria-pressed="${s === status}">${{ draft: "Waiting for you", sent: "Sent", skipped: "Skipped", all: "All" }[s]}</button>`).join("");
  view.innerHTML = `<section class="panel"><h2>Emails and LinkedIn notes</h2>
    <p class="sub">Every message is a draft until you send it. Edit it here, then Send (needs SMTP in .env), open it in your mail app, or copy a LinkedIn note.</p>
    <div class="filters" role="group">${tabs}</div>
    ${list.map(m => `<div class="mail"><div class="meta"><b>${esc(m.contact.name)}</b> · ${esc(m.contact.title || m.contact.role)} at ${esc(m.contact.company)}
      ${m.job ? ` · about ${esc(m.job.title)}` : ""} · ${esc(m.kind.replace("_", " "))}</div>${draftBlock(m, m.contact)}</div>`).join("") || `<div class="empty">No messages here.</div>`}</section>`;
  view.querySelectorAll("[data-s]").forEach(b => b.addEventListener("click", () => renderEmails(b.dataset.s)));
  wireDrafts(view, () => renderEmails(status));
}

// ---- Applications ------------------------------------------------------------------
const APP_STATUS = ["applied", "phone_screen", "interview", "offer", "rejected", "withdrawn", "ghosted"];
async function renderApps() {
  const list = await api("/api/applications");
  const by = s => list.filter(a => a.status === s).length;
  view.innerHTML = `<section class="panel"><h2>Applications</h2>
    <p class="sub">${list.length} applications: ${APP_STATUS.filter(by).map(s => `${by(s)} ${s.replace("_", " ")}`).join(", ") || "none yet"}. Replies found in your inbox (with IMAP set up) update this automatically.</p>
    <table class="list"><thead><tr><th>Applied</th><th>Company</th><th>Role</th><th>Status</th><th>Follow up</th><th>Notes</th></tr></thead><tbody>
    ${list.map(a => `<tr><td>${esc(a.applied_on)}</td><td>${esc(a.company)}</td><td>${a.url ? `<a href="${esc(a.url)}" target="_blank" rel="noopener">${esc(a.title)}</a>` : esc(a.title)}</td>
      <td><select data-id="${a.id}" aria-label="Status">${APP_STATUS.map(s => `<option value="${s}" ${s === a.status ? "selected" : ""}>${s.replace("_", " ")}</option>`).join("")}</select></td>
      <td>${esc(a.follow_up_on || "")}</td><td style="max-width:40ch;color:var(--slate);font-size:14px">${esc(a.notes || "")}</td></tr>`).join("")}
    </tbody></table></section>`;
  view.querySelectorAll("select[data-id]").forEach(s => s.addEventListener("change", async () => {
    await api(`/api/applications/${s.dataset.id}`, { method: "PUT", body: JSON.stringify({ status: s.value }) });
    toast("Status updated");
  }));
}

// ---- Activity ----------------------------------------------------------------------
async function renderActivity() {
  const list = await api("/api/activity");
  view.innerHTML = `<section class="panel"><h2>Activity</h2><p class="sub">Everything the agent and you did, newest first. The same log is in the Excel file.</p>
    <table class="list"><tbody>${list.map(e => `<tr><td style="white-space:nowrap;color:var(--slate)">${esc(String(e.at).replace("T", " ").slice(0, 16))}</td><td>${esc(e.kind.replace(/_/g, " "))}</td><td>${esc(e.detail)}</td></tr>`).join("")}</tbody></table></section>`;
}

// ---- Settings ----------------------------------------------------------------------
async function renderSettings() {
  const [p, s] = await Promise.all([api("/api/profile"), api("/api/status")]);
  const src = Object.entries(s.health.sources).map(([k, v]) => `<li><span class="${v.status === "ok" ? "ok" : v.status === "degraded" ? "meh" : "bad"}">${esc(v.status)}</span> ${esc(k)}: ${v.jobs} new · ${esc(v.note || "")} <span style="color:var(--slate)">(${esc(v.at)})</span></li>`).join("");
  const paused = Object.entries(s.health.paused).map(([k, v]) => `<li>${esc(k)}: ${esc(v.reason)}, ${v.minutes_left} min left</li>`).join("");
  const yes = (ok, label, fix) => `<li><span class="${ok ? "ok" : "meh"}">${ok ? "Ready" : "Not set up"}</span> ${label}${ok ? "" : ` · ${fix}`}</li>`;
  view.innerHTML = `<div class="grid2">
    <section class="panel form"><h2>Search preferences</h2>
      <label for="daily_count">Jobs per day</label><input id="daily_count" type="number" min="5" max="200" value="${p.daily_count}">
      <label for="startup_share">Share from startups and unicorns (%)</label><input id="startup_share" type="number" min="0" max="100" value="${Math.round(p.startup_share * 100)}">
      <fieldset class="roles"><legend>Roles to look for</legend>${Object.entries(p._families || {}).map(([k, label]) => `<label class="check"><input type="checkbox" name="family" value="${k}" ${(p.target_roles || []).includes(k) ? "checked" : ""}> ${esc(label)}</label>`).join("")}</fieldset>
      <label for="max_years_experience">Most years of experience a job may ask for (3 = under 4 years)</label><input id="max_years_experience" type="number" min="0" max="15" value="${p.max_years_experience}">
      <label class="check"><input type="checkbox" id="exclude_clearance" ${p.exclude_clearance !== false ? "checked" : ""}> Leave out jobs that ask for a security clearance (Secret, Top Secret, TS/SCI, polygraph)</label>
      <label class="check"><input type="checkbox" id="exclude_defense" ${p.exclude_defense !== false ? "checked" : ""}> Leave out defense, military and intelligence contractors, and jobs for federal agencies</label>
      <label for="exclude_companies">Companies to leave out (one per line)</label><textarea id="exclude_companies" style="min-height:70px">${esc((p.exclude_companies || []).join("\n"))}</textarea>
      <label for="max_per_company">Most jobs per company</label><input id="max_per_company" type="number" min="1" max="10" value="${p.max_per_company}">
      <label for="contacts_per_company">People to find per company</label><input id="contacts_per_company" type="number" min="0" max="6" value="${p.contacts_per_company}">
      <label for="follow_up_days">Draft a follow-up after (days)</label><input id="follow_up_days" type="number" min="3" max="30" value="${p.follow_up_days}">
      <label for="autofill_browser">Browser for Autofill</label><select id="autofill_browser"><option value="chrome" ${p.autofill_browser === "chrome" ? "selected" : ""}>Google Chrome</option><option value="edge" ${p.autofill_browser === "edge" ? "selected" : ""}>Microsoft Edge</option></select>
      <label for="background">One line about you (used in messages)</label><input id="background" value="${esc(p.background)}">
      <label for="resume_file">Your resume file (PDF or Word). Attached to applications that Claude hasn't tailored yet.</label>
      <p class="why" id="resume_file_status">Checking…</p><input id="resume_file" type="file" accept=".pdf,.docx">
      <label for="resume_text">Master resume (plain text; tailoring never adds anything that isn't here)</label><textarea id="resume_text">${esc(p.resume_text)}</textarea>
      <p><button class="btn primary" id="saveprof">Save preferences</button></p></section>
    <section class="panel"><h2>Connections</h2>
      <ul class="health">
        ${yes(s.contact_providers.length, "Finding people" + (s.contact_providers.length ? ` (${s.contact_providers.join(", ")})` : ""), "add HUNTER_API_KEY, APOLLO_API_KEY or BRAVE_API_KEY to .env")}
        ${yes(s.smtp, "Sending email from the app", "add SMTP settings to .env, or use Open in mail app")}
        ${yes(s.imap, "Reading replies", "add IMAP settings to .env")}
      </ul>
      <h3 style="margin-top:18px">Save jobs from LinkedIn or Jobright</h3>
      <p class="why">Drag this to your bookmarks bar. On any job page (LinkedIn while signed in, Jobright, a company site), click it to put that job at the top of today's list.</p>
      <p><a class="bm" id="bm" href="#">Save job</a></p>
      <h3 style="margin-top:18px">Sources, last run</h3><ul class="health">${src || "<li>No run yet.</li>"}</ul>
      ${paused ? `<details><summary>${Object.keys(s.health.paused).length} sites paused after rate limits (they resume on their own)</summary><ul class="health">${paused}</ul></details>` : ""}
      <p class="why">${s.counts.jobs} jobs found · ${s.counts.applications} applications · ${s.counts.contacts} contacts · ${s.counts.drafts} drafts waiting</p>
    </section></div>`;
  $("#saveprof").onclick = async () => {
    const num = id => Number($("#" + id).value);
    await api("/api/profile", { method: "PUT", body: JSON.stringify({
      daily_count: num("daily_count"), startup_share: num("startup_share") / 100, max_years_experience: num("max_years_experience"),
      max_per_company: num("max_per_company"), contacts_per_company: num("contacts_per_company"), follow_up_days: num("follow_up_days"),
      autofill_browser: $("#autofill_browser").value,
      target_roles: [...document.querySelectorAll('input[name="family"]:checked')].map(i => i.value),
      exclude_clearance: $("#exclude_clearance").checked, exclude_defense: $("#exclude_defense").checked,
      exclude_companies: $("#exclude_companies").value.split("\n").map(x => x.trim()).filter(Boolean), background: $("#background").value, resume_text: $("#resume_text").value }) });
    toast("Saved. Click Rebuild list on Today to apply it.");
  };
  const rfs = $("#resume_file_status");
  const showResume = i => { rfs.textContent = i.uploaded ? `Attached to untailored applications: ${i.name}` : "None uploaded yet. Until you add one, a plain Word copy of the master resume text below is used."; };
  api("/api/master-resume/info").then(showResume);
  $("#resume_file").onchange = async e => {
    const f = e.target.files[0];
    if (!f) return;
    const r = await fetch(`/api/master-resume?name=${encodeURIComponent(f.name)}`, { method: "POST", body: f });
    const j = await r.json();
    if (!r.ok) return toast(j.detail || "Upload failed");
    showResume(j);
    toast("Resume file saved.");
  };
  const bm = $("#bm");
  // The bookmark carries the page reader itself: job sites with strict
  // security rules would block loading it from this app.
  fetch("/save.js").then(r => r.text()).then(code => { bm.href = "javascript:" + encodeURIComponent(code.replace("__ORIGIN__", location.origin)); });
  bm.addEventListener("click", e => { e.preventDefault(); toast("Drag this to your bookmarks bar instead of clicking it."); });
}

show("today");
refreshDraftCount();
