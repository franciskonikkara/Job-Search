// Reads a resume (PDF, Word .docx or plain text) and pulls out the details
// application forms ask for. Everything runs inside the extension: the file
// never leaves your computer.
import * as pdfjs from "./pdfjs/pdf.min.mjs";

pdfjs.GlobalWorkerOptions.workerSrc = new URL("./pdfjs/pdf.worker.min.mjs", import.meta.url).href;

// ---- Text extraction ---------------------------------------------------------

export async function extractText(file) {
  const buf = await file.arrayBuffer();
  const name = (file.name || "").toLowerCase();
  if (name.endsWith(".pdf") || file.type === "application/pdf") return pdfText(buf);
  if (name.endsWith(".docx")) return docxText(buf);
  if (name.endsWith(".doc")) throw new Error("Old .doc files can't be read. Save it as .docx or PDF and try again.");
  return { text: new TextDecoder().decode(buf), links: [] };
}

async function pdfText(buf) {
  const doc = await pdfjs.getDocument({ data: new Uint8Array(buf), isEvalSupported: false }).promise;
  const lines = [], links = [];
  for (let n = 1; n <= doc.numPages; n++) {
    const page = await doc.getPage(n);
    const content = await page.getTextContent();
    // Rebuild lines from positioned text runs: same baseline = same line.
    const rows = [];
    for (const it of content.items) {
      if (!it.str && !it.hasEOL) continue;
      const y = Math.round(it.transform[5]);
      let row = rows.find(r => Math.abs(r.y - y) <= 2);
      if (!row) rows.push(row = { y, parts: [] });
      row.parts.push({ x: it.transform[4], w: it.width, s: it.str });
    }
    rows.sort((a, b) => b.y - a.y);
    for (const r of rows) {
      r.parts.sort((a, b) => a.x - b.x);
      let line = "", end = null;
      for (const p of r.parts) {
        // Blank runs don't move the cursor, so a wide gap between a name on
        // the left and a place or date on the right still reads as a gap.
        if (!p.s.trim()) continue;
        if (end !== null && p.x - end > 12) line += "  ";
        else if (end !== null && p.x - end > 1.5 && !line.endsWith(" ")) line += " ";
        line += p.s;
        end = p.x + p.w;
      }
      if (line.trim()) lines.push(line.replace(/\s+$/, ""));
    }
    for (const a of await page.getAnnotations()) if (a.url) links.push(a.url);
  }
  return { text: lines.join("\n"), links };
}

// .docx is a zip; read word/document.xml (and the link targets) without a library.
async function docxText(buf) {
  const files = await unzip(buf, ["word/document.xml", "word/_rels/document.xml.rels"]);
  const xml = files["word/document.xml"];
  if (!xml) throw new Error("This .docx has no document text.");
  const dom = new DOMParser().parseFromString(xml, "application/xml");
  const W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
  const out = [];
  for (const p of dom.getElementsByTagNameNS(W, "p")) {
    let s = "";
    for (const node of p.getElementsByTagNameNS(W, "*")) {
      if (node.localName === "t") s += node.textContent;
      else if (node.localName === "tab") s += "\t";
      else if (node.localName === "br") s += "\n";
    }
    out.push(s);
  }
  const links = [];
  const rels = files["word/_rels/document.xml.rels"];
  if (rels) for (const m of rels.matchAll(/Target="(https?:[^"]+)"/g)) links.push(m[1].replace(/&amp;/g, "&"));
  return { text: out.join("\n"), links };
}

async function unzip(buf, wanted) {
  const v = new DataView(buf);
  let eocd = -1;
  for (let i = buf.byteLength - 22; i >= Math.max(0, buf.byteLength - 66000); i--) {
    if (v.getUint32(i, true) === 0x06054b50) { eocd = i; break; }
  }
  if (eocd < 0) throw new Error("This file isn't a valid .docx.");
  const count = v.getUint16(eocd + 10, true);
  let at = v.getUint32(eocd + 16, true);
  const out = {};
  for (let k = 0; k < count; k++) {
    const method = v.getUint16(at + 10, true);
    const size = v.getUint32(at + 20, true);
    const nameLen = v.getUint16(at + 28, true), extraLen = v.getUint16(at + 30, true), commentLen = v.getUint16(at + 32, true);
    const local = v.getUint32(at + 42, true);
    const name = new TextDecoder().decode(new Uint8Array(buf, at + 46, nameLen));
    at += 46 + nameLen + extraLen + commentLen;
    if (!wanted.includes(name)) continue;
    const start = local + 30 + v.getUint16(local + 26, true) + v.getUint16(local + 28, true);
    const raw = new Uint8Array(buf, start, size);
    let bytes = raw;
    if (method === 8) {
      const stream = new Blob([raw]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
      bytes = new Uint8Array(await new Response(stream).arrayBuffer());
    }
    out[name] = new TextDecoder().decode(bytes);
  }
  return out;
}

// ---- Parsing -------------------------------------------------------------------

const MONTH = "(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)";
const DATE = `(?:${MONTH}\\.?\\s*,?\\s*\\d{4}|\\d{1,2}/\\d{4}|\\d{4})`;
const RANGE = new RegExp(`(${DATE})\\s*(?:-|–|—|to)\\s*(${DATE}|present|current|now|ongoing)`, "i");
const SINGLE = new RegExp(`(?:expected\\s+|graduat\\w*\\s*:?\\s*)?(${MONTH}\\.?\\s*\\d{4})`, "i");
const HEADINGS = {
  education: /^(education|academic background|academics)\b/i,
  experience: /^((work|professional|relevant|employment)\s+)?(experience|history)\b|^employment\b/i,
  skills: /^(technical\s+|core\s+)?(skills|competencies|technologies|tools)\b/i,
  projects: /^(academic\s+|personal\s+|selected\s+)?projects\b/i,
  certifications: /^(certifications?|licenses|certificates)\b/i,
  summary: /^(summary|profile|objective|about me|professional summary)\b/i,
  other: /^(leadership|activities|awards|honors|publications|volunteer|interests|languages|achievements|involvement)\b/i,
};
const TITLE_WORDS = /\b(intern|engineer|analyst|manager|specialist|developer|consultant|associate|assistant|administrator|architect|researcher|lead|director|officer|technician|scientist|coordinator|fellow|tutor|teaching|auditor|tester|designer|head|founder|president)\b/i;
const SCHOOL_WORDS = /\b(university|college|institute|school|academy|polytechnic)\b/i;
const DEGREE_RE = /\b(master(?:'s)?|bachelor(?:'s)?|ph\.?\s?d|doctor|associate(?:'s)?|m\.?\s?eng|m\.?\s?s\.?|b\.?\s?s\.?|b\.?\s?a\.?|m\.?\s?a\.?|b\.?\s?tech|m\.?\s?tech|b\.?\s?e\.?|mba|diploma)\b[^,|\n]*/i;

export function parseResume(text, links = []) {
  const lines = text.split(/\r?\n/).map(l => l.replace(/\t/g, "  ").replace(/\u00a0/g, " ").trimEnd());
  const all = lines.join("\n");
  const p = {};

  const email = all.match(/[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/i);
  if (email) p.email = email[0];
  const phone = all.match(/(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}\b/);
  if (phone) p.phone = phone[0].trim();

  const urls = [...links, ...(all.match(/(?:https?:\/\/)?(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+\/[^\s|,;)]*/gi) || [])];
  const full = u => (/^https?:/i.test(u) ? u : "https://" + u).replace(/[.)]+$/, "");
  const li = urls.find(u => /linkedin\.com\/in\//i.test(u));
  if (li) p.linkedin_url = full(li);
  const gh = urls.find(u => /github\.com\/[^/\s]+/i.test(u) && !/github\.com\/(features|about)/i.test(u));
  if (gh) p.github_url = full(gh).replace(/(github\.com\/[^/]+).*/i, "$1");
  const site = urls.find(u => !/linkedin|github|mailto|@/i.test(u) && /\.[a-z]{2,}\//i.test(full(u)));
  if (site) p.website = full(site);

  // Name: the first line that looks like a person's name.
  for (const l of lines.slice(0, 8)) {
    const s = l.split(/\s{2,}|\|/)[0].trim();
    if (!s || /@|\d|http|resume|curriculum/i.test(s)) continue;
    const parts = s.split(/\s+/);
    if (parts.length >= 2 && parts.length <= 5 && parts.every(w => /^[A-Za-z][A-Za-z.'-]*$/.test(w))) {
      const t = parts.map(w => w.length > 1 && w === w.toUpperCase() ? w[0] + w.slice(1).toLowerCase() : w);
      p.last_name = t.pop();
      p.first_name = t.join(" ");
      break;
    }
  }

  const loc = lines.slice(0, 10).join("  ").match(/\b([A-Z][a-zA-Z.]+(?:\s[A-Z][a-zA-Z.]+){0,2}),\s*([A-Z]{2})\b(?:\s+(\d{5}))?/);
  if (loc) {
    p.city = loc[1]; p.state = loc[2]; if (loc[3]) p.zip = loc[3];
    p.location = `${loc[1]}, ${loc[2]}`;
    p.country = "United States";
  }

  // Split into sections.
  const sections = { header: [] };
  let cur = "header";
  for (const l of lines) {
    const t = l.trim().replace(/[:\s]+$/, "");
    const key = t.length < 45 && Object.keys(HEADINGS).find(k => HEADINGS[k].test(t));
    if (key && (t === t.toUpperCase() || t.split(/\s+/).length <= 4)) { cur = key; sections[cur] = sections[cur] || []; continue; }
    (sections[cur] = sections[cur] || []).push(l);
  }

  p.education = parseEducation(sections.education || []);
  p.experience = parseExperience(sections.experience || []);
  p.skills = parseSkills(sections.skills || []);
  if (p.education[0]) {
    const e = p.education[0];
    Object.assign(p, { school: e.school || "", degree: e.degree || "", major: e.major || "", gpa: e.gpa || "", graduation: e.end || "" });
  }
  const rankOf = { "Doctorate": 4, "Master's": 3, "Bachelor's": 2, "Associate's": 1, "": 0 };
  const levels = p.education.map(e => degreeLevel(e.degree || "")).sort((a, b) => rankOf[b] - rankOf[a]);
  if (levels[0]) p.degree_level = levels[0];
  if (p.experience[0]) { p.current_company = p.experience[0].company || ""; p.current_title = p.experience[0].title || ""; }
  const yrs = yearsOfExperience(p.experience);
  if (yrs !== null) p.years_experience = String(yrs);
  return p;
}

const PLACE = /\s+((?:[A-Z][a-zA-Z.]+\s){0,2}[A-Z][a-zA-Z.]+,\s*(?:[A-Z]{2}|India|Canada|USA|United States))$/;

function cells(line) {
  const out = [];
  for (const c of line.split(/\s{2,}|\s[|•·]\s|\s[-–—]\s(?=[A-Z])|\t/).map(s => s.trim()).filter(Boolean)) {
    // "Acme Inc. Austin, TX" -> "Acme Inc.", "Austin, TX"
    const m = c.match(PLACE);
    if (m && c.length > m[0].length + 2) out.push(c.slice(0, c.length - m[0].length).trim(), m[1]);
    else out.push(c);
  }
  return out;
}

function degreeLevel(d) {
  if (/ph\.?\s?d|doctor/i.test(d)) return "Doctorate";
  if (/master|\bm\.?\s?(s|a|eng|tech|e)\b\.?|mba/i.test(d)) return "Master's";
  if (/bachelor|\bb\.?\s?(s|a|e|tech|sc|eng)\b\.?/i.test(d)) return "Bachelor's";
  if (/associate/i.test(d)) return "Associate's";
  return "";
}

function parseEducation(lines) {
  const out = [];
  let e = null;
  for (const raw of lines) {
    const l = raw.trim();
    if (!l) continue;
    const isBullet = /^[•\-*▪◦●]/.test(l);
    const school = !isBullet && cells(l).find(c => SCHOOL_WORDS.test(c));
    if (school) { e = { school: school.replace(RANGE, "").replace(SINGLE, "").trim().replace(/[,|]$/, "") }; out.push(e); }
    if (!e) continue;
    const deg = !isBullet && !e.degree && l.match(DEGREE_RE);
    if (deg) {
      const d = deg[0].replace(RANGE, "").replace(SINGLE, "").replace(/\s{2,}.*/, "").trim().replace(/[,|]$/, "");
      e.degree = d;
      // "Master of Engineering in Cybersecurity" -> Cybersecurity; "B.S. Computer Science" -> Computer Science.
      const m = d.match(/\bin\s+(.+)$/i) || d.match(/\bof\s+(?:science|arts)\s+(?:in\s+)?(.+)$/i)
        || d.match(/^(?:b\.?\s?s|m\.?\s?s|b\.?\s?a|m\.?\s?a|b\.?\s?tech|m\.?\s?tech|b\.?\s?e|m\.?\s?eng)\.?,?\s+(.+)$/i);
      if (m) e.major = m[1].trim();
    }
    const gpa = l.match(/\bgpa\b[:\s]*([0-4]\.\d{1,2})/i) || l.match(/\b([0-4]\.\d{1,2})\s*\/\s*4\.0/);
    if (gpa && !e.gpa) e.gpa = gpa[1];
    const r = l.match(RANGE);
    if (r && !e.end) { e.start = r[1]; e.end = r[2]; }
    else { const s = l.match(SINGLE); if (s && !e.end) e.end = s[1]; }
    const loc = !isBullet && l.match(/\b([A-Z][a-zA-Z.]+(?:\s[A-Z][a-zA-Z.]+)?),\s*([A-Z]{2})\b/);
    if (loc && !e.location) e.location = loc[0];
  }
  return out.filter(e => e.school);
}

function parseExperience(lines) {
  const out = [];
  let e = null, pending = [];
  for (const raw of lines) {
    const l = raw.trim();
    if (!l) continue;
    // Word list items lose their bullet characters, so long sentence-like
    // lines count as bullets too.
    const isBullet = /^[•\-*▪◦●]/.test(l) || l.length > 90 || (l.length > 50 && /[.;]$/.test(l));
    const r = !isBullet && l.match(RANGE);
    if (r) {
      // A dated line starts a new role. Its company and title are on this
      // line, the line before it, or the line after it.
      e = { start: r[1], end: r[2], summary: [] };
      out.push(e);
      const rest = cells(l.replace(RANGE, " ")).filter(c => !/^[,|]$/.test(c));
      const ctx = [...pending.slice(-2).flatMap(cells), ...rest];
      assignRole(e, ctx);
      pending = [];
      continue;
    }
    if (isBullet) { if (e) e.summary.push(l.replace(/^[•\-*▪◦●]\s*/, "")); continue; }
    if (e && (!e.company || !e.title) && !e.summary.length) { assignRole(e, cells(l)); continue; }
    pending.push(l);
  }
  for (const x of out) x.summary = x.summary.join("\n");
  return out.filter(x => x.company || x.title);
}

function assignRole(e, parts) {
  for (const c0 of parts) {
    const c = c0.replace(/[,|]$/, "").trim();
    if (!c || /^[A-Z][a-zA-Z.]+(?:\s[A-Z][a-zA-Z.]+)?,\s*[A-Z]{2}$/.test(c) || /^remote$/i.test(c)) { if (c) e.location = e.location || c; continue; }
    if (!e.title && TITLE_WORDS.test(c)) e.title = c;
    else if (!e.company) e.company = c;
  }
}

function parseSkills(lines) {
  const out = [];
  for (const l of lines) {
    for (const s of splitTop(l)) {
      // Drop category labels: "Languages: Python" -> "Python".
      const t = s.trim().replace(/^[-*▪◦●]\s*/, "").replace(/^[A-Za-z][\w &/-]{0,30}:\s*/, "").replace(/\.$/, "");
      if (t && t.length < 80 && !out.includes(t)) out.push(t);
    }
  }
  return out;
}

// Split on commas / semicolons / bullets, but not inside parentheses:
// "Cloud Security (AWS, Azure, GCP)" stays one skill.
function splitTop(s) {
  const out = []; let cur = "", depth = 0;
  for (const ch of s) {
    if (ch === "(" || ch === "[") depth++;
    if ((ch === ")" || ch === "]") && depth) depth--;
    if (!depth && /[,;|•·]/.test(ch)) { out.push(cur); cur = ""; } else cur += ch;
  }
  out.push(cur);
  return out;
}

function yearsOfExperience(exp) {
  const toDate = s => {
    if (!s) return null;
    if (/present|current|now|ongoing/i.test(s)) return new Date();
    const d = new Date(s.replace(/\./g, "").replace(/sept/i, "sep"));
    if (!isNaN(d)) return d;
    const y = s.match(/\d{4}/);
    return y ? new Date(+y[0], 0, 1) : null;
  };
  let months = 0;
  for (const e of exp) {
    const a = toDate(e.start), b = toDate(e.end);
    if (a && b && b >= a) months += (b.getFullYear() - a.getFullYear()) * 12 + b.getMonth() - a.getMonth() + 1;
  }
  return exp.length ? Math.round(months / 12) : null;
}
