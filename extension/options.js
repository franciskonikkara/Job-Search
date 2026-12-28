import { extractText, parseResume } from "./lib/resume-parse.js";
import { get, set, DEFAULTS } from "./lib/store.js";

const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

const YN = ["", "Yes", "No"];
const DECLINE = "I don't wish to answer";

// [key, label, type/options, wide?]
const SECTIONS = [
  ["Contact", "", [
    ["first_name", "First name"], ["last_name", "Last name"], ["preferred_name", "Preferred name (if different)"],
    ["email", "Email", "email"], ["phone", "Phone", "tel"], ["pronouns", "Pronouns (optional)"],
  ]],
  ["Links", "", [
    ["linkedin_url", "LinkedIn", "url"], ["github_url", "GitHub", "url"], ["website", "Website or portfolio", "url"],
  ]],
  ["Where you live", "", [
    ["address", "Street address"], ["city", "City"], ["state", "State (e.g. MD)"], ["zip", "ZIP code"],
    ["country", "Country"], ["location", "Location as you'd write it (City, ST)"],
  ]],
  ["Work eligibility", "Answered the same way on every form. Change them here if your status changes.", [
    ["authorized_to_work_us", "Authorized to work in the US?", YN],
    ["requires_sponsorship", "Will you now or later need visa sponsorship?", YN],
    ["us_citizen", "US citizen?", YN],
    ["over_18", "18 or older?", YN],
    ["willing_to_relocate", "Willing to relocate?", YN],
    ["previously_employed", "Usual answer to \"Have you worked here before?\"", YN],
    ["immigration_case", "Active immigration case now (H-1B extension, green card)?", YN],
  ]],
  ["Current role and education", "Filled from your resume. Education and experience below hold the full history.", [
    ["current_company", "Current or last employer"], ["current_title", "Current or last title"],
    ["years_experience", "Years of experience"], ["school", "School"], ["degree", "Degree"],
    ["degree_level", "Highest degree", ["", "High school", "Associate's", "Bachelor's", "Master's", "Doctorate"]],
    ["major", "Field of study"], ["gpa", "GPA"], ["graduation", "Graduation (e.g. May 2026)"],
  ]],
  ["Common questions", "", [
    ["how_did_you_hear", "How did you hear about us?"], ["salary_expectation", "Salary expectation"],
    ["earliest_start", "Earliest start date"], ["notice_period", "Notice period"],
  ]],
  ["Voluntary self-identification", "Forms ask these for US equal-opportunity reporting. Leave them as \"don't wish to answer\" or set your own.", [
    ["gender", "Gender", [DECLINE, "Male", "Female", "Non-binary"]],
    ["hispanic", "Hispanic or Latino?", [DECLINE, "Yes", "No"]],
    ["race", "Race", [DECLINE, "Asian", "Black or African American", "White", "American Indian or Alaska Native", "Native Hawaiian or Other Pacific Islander", "Two or More Races"]],
    ["veteran", "Protected veteran?", [DECLINE, "No", "Yes"]],
    ["disability", "Disability?", [DECLINE, "No", "Yes"]],
  ]],
  ["Cover letter", "Used when a form asks for a cover letter and Job Desk has none for that job.", [
    ["cover_letter", "Default cover letter", "textarea", true],
  ]],
];

let profile = {};
let resumeFile = null;
let fresh = new Set();

function field([key, label, type, wide]) {
  const v = profile[key] ?? "";
  const cls = `${wide ? "wide" : ""}`;
  if (Array.isArray(type)) {
    const opts = type.map(o => `<option ${o === v ? "selected" : ""} value="${esc(o)}">${esc(o || "Leave blank")}</option>`).join("");
    return `<label class="${cls}">${esc(label)}<select name="${key}">${opts}</select></label>`;
  }
  if (type === "textarea") return `<label class="${cls}">${esc(label)}<textarea name="${key}">${esc(v)}</textarea></label>`;
  return `<label class="${cls}">${esc(label)}<input name="${key}" type="${type || "text"}" value="${esc(v)}" class="${fresh.has(key) ? "fresh" : ""}"></label>`;
}

const ROWS = {
  education: { title: "Education", add: "Add school", cols: [["school", "School"], ["degree", "Degree"], ["major", "Field of study"], ["start", "Start"], ["end", "End"], ["gpa", "GPA"]] },
  experience: { title: "Experience", add: "Add a role", cols: [["company", "Company"], ["title", "Title"], ["location", "Location"], ["start", "Start"], ["end", "End"], ["summary", "What you did", "textarea"]] },
  qa: { title: "Saved answers", note: "Answers to questions you see often (\"Why do you want to work here?\" is better left to Job Desk's tailored drafts). Matched to questions by their wording.", add: "Add an answer", cols: [["q", "Question", "wide"], ["a", "Your answer", "textarea"]] },
};

function rowsHtml(kind) {
  const spec = ROWS[kind];
  const items = profile[kind] || [];
  const cards = items.map((it, i) => `<div class="rowcard" data-kind="${kind}" data-i="${i}">
    <button type="button" class="remove" data-remove="${kind}:${i}" aria-label="Remove">Remove</button>
    ${spec.cols.map(([k, l, t]) => t === "textarea"
      ? `<label class="wide">${esc(l)}<textarea data-k="${k}">${esc(it[k])}</textarea></label>`
      : `<label class="${t === "wide" ? "wide" : ""}">${esc(l)}<input data-k="${k}" value="${esc(it[k])}"></label>`).join("")}
  </div>`).join("");
  return `<fieldset><legend>${spec.title}</legend>${spec.note ? `<p class="muted">${esc(spec.note)}</p>` : ""}
    <div class="rows">${cards || `<p class="muted">None yet.</p>`}</div>
    <button type="button" class="btn add" data-add="${kind}">${spec.add}</button></fieldset>`;
}

function render() {
  const parts = SECTIONS.map(([title, note, fields]) => `<fieldset><legend>${esc(title)}</legend>${note ? `<p class="muted">${esc(note)}</p>` : ""}<div class="grid">${fields.map(field).join("")}</div></fieldset>`);
  parts.splice(5, 0, rowsHtml("education"), rowsHtml("experience"));
  parts.push(`<fieldset><legend>Skills</legend><div class="grid"><label class="wide">Comma-separated<textarea name="skills">${esc((profile.skills || []).join(", "))}</textarea></label></div></fieldset>`);
  parts.push(rowsHtml("qa"));
  parts.push(`<fieldset><legend>Job Desk</legend><p class="muted">When the Job Desk app is running, the extension uses the tailored resume, cover letter and drafted answers for jobs in your daily list.</p>
    <div class="grid"><label>Use Job Desk<select id="jd_on"><option value="1">Yes</option><option value="0">No</option></select></label>
    <label>Job Desk address<input id="jd_url" type="url"></label></div></fieldset>`);
  $("#form").innerHTML = parts.join("");
  $("#resumeName").textContent = resumeFile ? `Attached to applications: ${resumeFile.name}` : "";
}

function collect() {
  const f = $("#form");
  for (const el of f.querySelectorAll("[name]")) profile[el.name] = el.value.trim();
  profile.skills = (f.querySelector('[name="skills"]').value || "").split(",").map(s => s.trim()).filter(Boolean);
  for (const kind of Object.keys(ROWS)) {
    profile[kind] = [...f.querySelectorAll(`.rowcard[data-kind="${kind}"]`)].map(card => {
      const o = {};
      for (const el of card.querySelectorAll("[data-k]")) o[el.dataset.k] = el.value.trim();
      return o;
    }).filter(o => Object.values(o).some(Boolean));
  }
}

async function save(quiet) {
  collect();
  const settings = { jobDesk: $("#jd_on").value === "1", jobDeskUrl: ($("#jd_url").value || DEFAULTS.settings.jobDeskUrl).replace(/\/+$/, "") };
  await set({ profile, settings });
  if (!quiet) { $("#saved").textContent = "Saved."; setTimeout(() => ($("#saved").textContent = ""), 2500); }
}

function note(text, bad) {
  const n = $("#parseNote");
  n.hidden = !text;
  n.textContent = text || "";
  n.classList.toggle("bad", !!bad);
}

async function readResume(file) {
  note(`Reading ${file.name}…`);
  try {
    const { text, links } = await extractText(file);
    if (text.replace(/\s/g, "").length < 50) throw new Error("No text found. If it's a scanned image, export it from Word or Google Docs as a PDF with real text.");
    const parsed = parseResume(text, links);
    collect();
    fresh = new Set();
    // Fill blanks only: anything you typed or fixed stays.
    for (const [k, v] of Object.entries(parsed)) {
      if (Array.isArray(v)) { if (v.length && !(profile[k] || []).length) profile[k] = v; continue; }
      if (v && !profile[k]) { profile[k] = v; fresh.add(k); }
    }
    profile.resume_text = text;
    const b64 = await toBase64(file);
    resumeFile = { name: file.name, type: file.type || guessType(file.name), b64 };
    await set({ resumeFile });
    render();
    await loadSettings();
    await save(true);
    note(`Read ${file.name}. New details are highlighted; check them, fix anything that came out wrong, and save. Found ${parsed.experience.length} role${parsed.experience.length === 1 ? "" : "s"}, ${parsed.education.length} school${parsed.education.length === 1 ? "" : "s"} and ${parsed.skills.length} skills.`);
  } catch (e) {
    note(`Couldn't read ${file.name}: ${e.message || e}`, true);
  }
}

function guessType(name) {
  return name.endsWith(".pdf") ? "application/pdf"
    : name.endsWith(".docx") ? "application/vnd.openxmlformats-officedocument.wordprocessingml.document" : "text/plain";
}

function toBase64(file) {
  return new Promise((res, rej) => {
    const r = new FileReader();
    r.onload = () => res(String(r.result).split(",")[1]);
    r.onerror = () => rej(r.error);
    r.readAsDataURL(file);
  });
}

async function fromJobDesk() {
  const url = ($("#jd_url").value || DEFAULTS.settings.jobDeskUrl).replace(/\/+$/, "");
  note("Asking Job Desk…");
  try {
    const r = await fetch(`${url}/api/profile`);
    if (!r.ok) throw new Error(`it answered ${r.status}`);
    const jd = await r.json();
    collect();
    fresh = new Set();
    const a = jd.answers || {};
    const map = {
      first_name: jd.first_name, last_name: jd.last_name, email: jd.email, phone: jd.phone, location: jd.location,
      linkedin_url: jd.linkedin_url, github_url: jd.github_url, website: jd.website,
      current_company: jd.current_company, current_title: jd.current_title, school: jd.school, degree: jd.degree,
      graduation: jd.graduation, authorized_to_work_us: jd.authorized_to_work_us, requires_sponsorship: jd.requires_sponsorship,
      how_did_you_hear: a.how_did_you_hear, willing_to_relocate: a.willing_to_relocate,
      salary_expectation: a.salary_expectation, earliest_start: a.earliest_start,
    };
    const loc = (jd.location || "").match(/^(.+?),\s*([A-Z]{2})\b/);
    if (loc) Object.assign(map, { city: loc[1], state: loc[2], country: "United States" });
    for (const [k, v] of Object.entries(map)) if (v && !profile[k]) { profile[k] = v; fresh.add(k); }
    if (jd.resume_text) {
      const parsed = parseResume(jd.resume_text);
      for (const k of ["education", "experience", "skills"]) if (parsed[k].length && !(profile[k] || []).length) profile[k] = parsed[k];
      for (const k of ["major", "gpa", "years_experience", "zip"]) if (parsed[k] && !profile[k]) { profile[k] = parsed[k]; fresh.add(k); }
      profile.resume_text = jd.resume_text;
    }
    render();
    await loadSettings();
    await save(true);
    note(`Copied ${fresh.size} details from Job Desk. Choose your resume file too, so it can be attached to applications.`);
  } catch (e) {
    note(`Couldn't reach Job Desk at ${url} (${e.message || e}). Start it with: .venv\\Scripts\\python -m jobagent serve`, true);
  }
}

async function loadSettings() {
  const { settings = DEFAULTS.settings } = await get(["settings"]);
  $("#jd_on").value = settings.jobDesk ? "1" : "0";
  $("#jd_url").value = settings.jobDeskUrl;
}

// ---- Events -------------------------------------------------------------------
$("#file").addEventListener("change", e => e.target.files[0] && readResume(e.target.files[0]));
$("#jobdesk").addEventListener("click", fromJobDesk);
$("#save").addEventListener("click", () => save());
const drop = $("#drop");
drop.addEventListener("dragover", e => { e.preventDefault(); drop.classList.add("over"); });
drop.addEventListener("dragleave", () => drop.classList.remove("over"));
drop.addEventListener("drop", e => { e.preventDefault(); drop.classList.remove("over"); const f = e.dataTransfer.files[0]; if (f) readResume(f); });
$("#form").addEventListener("click", async e => {
  const add = e.target.dataset.add, rm = e.target.dataset.remove;
  if (!add && !rm) return;
  collect();
  if (add) (profile[add] = profile[add] || []).push({});
  if (rm) { const [k, i] = rm.split(":"); profile[k].splice(+i, 1); }
  const s = { jd_on: $("#jd_on").value, jd_url: $("#jd_url").value };
  render();
  $("#jd_on").value = s.jd_on; $("#jd_url").value = s.jd_url;
});

(async () => {
  const st = await get(["profile", "resumeFile"]);
  profile = st.profile || { country: "United States", authorized_to_work_us: "Yes", requires_sponsorship: "Yes", over_18: "Yes", previously_employed: "No", how_did_you_hear: "Company website" };
  resumeFile = st.resumeFile || null;
  render();
  await loadSettings();
})();
