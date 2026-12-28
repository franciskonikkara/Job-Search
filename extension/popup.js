const $ = s => document.querySelector(s);
const send = msg => chrome.runtime.sendMessage(msg);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
let pickId = null;

function visa(x) {
  const out = [];
  if (x.h1b_score) out.push(`H-1B score ${x.h1b_score}`);
  if (x.everify === "Open") out.push("E-Verify");
  if (x.h1b_score === 0 && x.everify !== "Open") out.push("No H-1B / E-Verify record");
  if (x.startup) out.push(x.startup);
  return out;
}

function jobCard(page, m, saved) {
  const src = m || saved || {};
  const title = src.title || (page && page.title);
  const company = src.company || (page && page.company);
  if (!title) return `<p class="muted">No job found on this page. Open a job posting or application.</p>`;
  const f = (page && page.flags) || {};
  const facts = [...visa(src)];
  if (f.salary) facts.push(esc(f.salary));
  if (f.work_model) facts.push(esc(f.work_model));
  if (f.posted) facts.push(esc(f.posted));
  const warns = [...(src.warnings || [])];
  if (f.citizen_only) warns.unshift("Jobright: U.S. citizens only");
  if (f.clearance) warns.unshift("Jobright: clearance required");
  if (page && page.source === "jobright" && f.h1b_sponsor === false && !f.citizen_only) facts.push("Jobright: no H-1B history noted");
  if (f.h1b_sponsor) facts.push("Jobright: sponsors H-1B");
  return `<div class="job"><h2>${esc(title)}</h2><p class="co">${esc(company || "")}${page && page.location ? " · " + esc(page.location) : ""}</p>
    ${facts.length ? `<p class="facts">${facts.map(x => `<span>${x}</span>`).join("")}</p>` : ""}
    ${warns.length ? `<div class="warn"><b>Before you apply</b><ul>${warns.map(w => `<li>${esc(w)}</li>`).join("")}</ul></div>` : ""}</div>`;
}

async function load() {
  const s = await send({ type: "status" });
  if (s.error) { $("#job").innerHTML = `<p class="bad">${esc(s.error)}</p>`; return; }
  const page = s.page && !s.page.error ? s.page : null;
  const jd = s.jobDesk;
  const m = jd && jd.match;
  pickId = m ? m.pick_id : null;
  $("#job").innerHTML = page || m ? jobCard(page, m) : `<p class="muted">${esc(s.page && s.page.error && /Cannot access|cannot be scripted/i.test(s.page.error) ? "Chrome doesn't let extensions read this page." : "No job found on this page.")}</p>`;
  $("#actions").hidden = false;

  const onJobright = page && page.source === "jobright";
  const track = $("#track");
  if (!jd || !jd.connected) {
    track.disabled = true;
    track.textContent = "Start Job Desk to use the tracker";
  } else if (m) {
    track.outerHTML = `<p class="tracked">In your tracker${m.status ? ` (${esc(m.status)})` : ""}${jd.linked ? ", opened from the job you saved" : ""}${m.resume ? ". Tailored resume ready" : ""}</p>`;
  } else if (!page || !page.title) {
    track.hidden = true;
  } else {
    track.onclick = save;
  }
  // On a job page with no form (Jobright, LinkedIn), saving comes first.
  if (page && !page.hasForm) {
    $("#fill").classList.remove("primary");
    if (track && !m) track.classList.add("primary");
    if (onJobright) $("#kbd").textContent = "Next: click Apply Now on Jobright. On the application page, open this again and click Fill. It will know which job it is.";
  }
  $("#fill").onclick = fill;
  // Tailoring and the Word resume need Job Desk.
  if (!jd || !jd.connected || !(page && page.title || m)) $("#tailor").hidden = true;
  else {
    $("#tailor").onclick = tailor;
    if (m && m.resume) showDownload(m.ats_after);
    if (pickId) send({ type: "tailor-status", pickId }).then(t => { if (t && t.status === "running") watch(t); });
  }
  $("#applied").onclick = applied;
  if (!jd || !jd.connected) $("#applied").hidden = true;

  // Who you are, and permissions.
  $("#status").innerHTML = s.hasProfile
    ? `Filling as ${esc(s.name || "you")} · resume: ${esc(m && m.resume ? m.resume.name + " (tailored)" : s.resume || (jd && jd.connected ? "master resume from Job Desk" : "none"))} · <a href="#" id="opts2">edit</a>`
    : `<span class="meh">No profile yet.</span> <a href="#" id="opts2">Add your resume</a>`;
  $("#opts2").onclick = e => { e.preventDefault(); chrome.runtime.openOptionsPage(); };
  if (!s.allSites) {
    $("#perm").innerHTML = `<div class="note">Many company sites embed the form from Greenhouse or Workday in a frame, and Jobright opens applications in a new tab. Allow the extension on all sites so it can read and fill those. It only acts when you click.<br><button class="btn" id="allow">Allow on all sites</button></div>`;
    $("#allow").onclick = async () => {
      if (await chrome.permissions.request({ origins: ["https://*/*", "http://*/*"] })) $("#perm").innerHTML = "";
    };
  }
}

async function save() {
  const b = $("#track");
  b.disabled = true; b.textContent = "Saving…";
  const r = await send({ type: "capture" });
  if (r.error) { b.disabled = false; b.textContent = "Add to my tracker"; $("#result").innerHTML = `<p class="bad">${esc(r.error)}</p>`; return; }
  pickId = r.id;
  const page = (await send({ type: "status" })).page;
  $("#job").innerHTML = jobCard(page, null, r);
  b.outerHTML = `<p class="tracked">Saved to your tracker: #${r.rank} on today's list. The next Claude run tailors a resume for it.</p>`;
}

function showDownload(ats) {
  const d = $("#download");
  d.hidden = false;
  d.textContent = `Download tailored resume (Word)${ats ? `, ATS ${ats}` : ""}`;
  d.onclick = async () => {
    const r = await send({ type: "resume", pickId });
    if (r.error) { $("#result").innerHTML = `<p class="bad">${esc(r.error)}</p>`; return; }
    const bin = atob(r.resume.b64), bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([bytes], { type: r.resume.type }));
    a.download = r.resume.name;
    a.click();
  };
}

function watch(t) {
  const st = $("#tailorStatus"), b = $("#tailor");
  st.hidden = false;
  st.textContent = t.message || "Claude is tailoring…";
  b.disabled = true;
  b.textContent = "Tailoring…";
  const timer = setInterval(async () => {
    const s = await send({ type: "tailor-status", pickId });
    if (!s || s.status === "running") { if (s && s.message) st.textContent = s.message; return; }
    clearInterval(timer);
    b.disabled = false;
    b.textContent = "Tailor again";
    st.textContent = s.message || "";
    st.className = s.status === "error" ? "hint bad" : "hint ok";
    if (s.status === "done") showDownload((s.message.match(/ATS score (\d+)/) || [])[1]);
  }, 5000);
}

async function tailor() {
  const t = await send({ type: "tailor", pickId });
  if (t.error) { $("#result").innerHTML = `<p class="bad">${esc(t.error)}</p>`; return; }
  pickId = t.pickId;
  watch(t);
}

async function fill() {
  $("#fill").disabled = true;
  $("#fill").textContent = "Filling…";
  const r = await send({ type: "fill" });
  $("#fill").disabled = false;
  $("#fill").textContent = "Fill again";
  if (r.error) {
    $("#result").innerHTML = `<p class="bad">${esc(/Cannot access|cannot be scripted/i.test(r.error) ? "Chrome doesn't let extensions fill this page." : r.error)}</p>`;
    return;
  }
  let html = `<p><b class="ok">Filled ${r.filled} field${r.filled === 1 ? "" : "s"}.</b> `;
  html += r.needs.length ? `${r.needs.length} still need you (outlined in red):</p><ul>${r.needs.slice(0, 12).map(n => `<li>${esc(n.slice(0, 80))}</li>`).join("")}</ul>` : `Nothing required is left empty.</p>`;
  if (!r.resume) html += `<p class="bad">No resume to attach. Choose your resume file on the profile page.</p>`;
  html += `<p class="muted">Check every answer, then press Submit on the page yourself.</p>`;
  $("#result").innerHTML = html;
}

async function applied() {
  const b = $("#applied");
  b.disabled = true;
  const a = await send({ type: "applied", pickId });
  b.outerHTML = a.ok ? `<p class="ok">Marked applied in Job Desk. Follow-up reminder set.</p>` : `<p class="bad">${esc(a.error)}</p>`;
}

$("#opts").onclick = e => { e.preventDefault(); chrome.runtime.openOptionsPage(); };
$("#shortcut").onclick = e => { e.preventDefault(); chrome.tabs.create({ url: "chrome://extensions/shortcuts" }); };
load();
