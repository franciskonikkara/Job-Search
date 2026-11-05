const { useState, useEffect, useCallback } = React;

const API = ""; // same origin as the served frontend

// --- API helpers -----------------------------------------------------------
async function api(path, options = {}) {
  const res = await fetch(API + path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch (e) {}
    throw new Error(detail);
  }
  if (res.status === 204) return null;
  return res.json();
}

const STATUSES = [
  "Saved", "Ready to Apply", "Applied", "Under Review", "Recruiter Contacted",
  "Interview", "Technical Interview", "Final Interview", "Offer",
  "Rejected", "Withdrawn", "No Response", "Closed",
];
const SPONSORSHIP = [
  "Confirmed Yes", "Confirmed No", "Requested", "Unknown",
  "Previously Sponsored", "Currently Sponsoring", "Job Posting Says No",
];

function badgeClass(status) {
  const s = (status || "").toLowerCase();
  if (s.includes("interview")) return "interview";
  if (s === "applied" || s.includes("review") || s.includes("contacted")) return "applied";
  if (s === "rejected" || s.includes("withdrawn")) return "rejected";
  if (s === "offer") return "offer";
  return "saved";
}

// --- Toast ------------------------------------------------------------------
function useToast() {
  const [msg, setMsg] = useState(null);
  const show = useCallback((m) => {
    setMsg(m);
    setTimeout(() => setMsg(null), 3000);
  }, []);
  const node = msg ? <div className="toast">{msg}</div> : null;
  return [node, show];
}

// --- Dashboard cards --------------------------------------------------------
function Cards({ stats }) {
  if (!stats) return null;
  const items = [
    { label: "Total Applications", value: stats.total_applications, cls: "accent" },
    { label: "Applied This Week", value: stats.applied_this_week, cls: "" },
    { label: "Interviews", value: stats.interviews, cls: "green" },
    { label: "Offers", value: stats.offers, cls: "amber" },
    { label: "Rejections", value: stats.rejections, cls: "red" },
    { label: "Pending Response", value: stats.pending_response, cls: "" },
    { label: "Follow-ups Due", value: stats.follow_ups_due, cls: "amber" },
    { label: "Saved (not applied)", value: stats.jobs_saved_not_applied, cls: "" },
  ];
  return (
    <div className="cards">
      {items.map((it) => (
        <div className="card" key={it.label}>
          <div className="label">{it.label}</div>
          <div className={"value " + it.cls}>{it.value}</div>
        </div>
      ))}
    </div>
  );
}

// --- Application modal ------------------------------------------------------
function AppModal({ initial, onClose, onSaved, showToast }) {
  const isEdit = !!initial;
  const [form, setForm] = useState(
    initial
      ? {
          status: initial.status,
          date_applied: initial.date_applied || "",
          response: initial.response || "",
          notes: initial.notes || "",
          application_url: initial.application_url || "",
        }
      : {
          company_name: "",
          position: "",
          link: "",
          location: "",
          status: "Applied",
          sponsorship_status: "Unknown",
          date_applied: new Date().toISOString().slice(0, 10),
          notes: "",
        }
  );
  const set = (k, v) => setForm({ ...form, [k]: v });

  async function save() {
    try {
      const body = { ...form };
      Object.keys(body).forEach((k) => body[k] === "" && (body[k] = null));
      if (isEdit) {
        await api(`/api/applications/${initial.id}`, {
          method: "PATCH", body: JSON.stringify(body),
        });
      } else {
        await api("/api/applications", {
          method: "POST", body: JSON.stringify(body),
        });
      }
      showToast(isEdit ? "Application updated" : "Application added");
      onSaved();
      onClose();
    } catch (e) {
      showToast("Error: " + e.message);
    }
  }

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <h3>{isEdit ? "Edit Application" : "Add Application"}</h3>
        <div className="form-grid">
          {!isEdit && (
            <React.Fragment>
              <div>
                <label>Company</label>
                <input type="text" value={form.company_name}
                  onChange={(e) => set("company_name", e.target.value)} />
              </div>
              <div>
                <label>Position</label>
                <input type="text" value={form.position}
                  onChange={(e) => set("position", e.target.value)} />
              </div>
              <div className="full">
                <label>Job Link</label>
                <input type="text" value={form.link}
                  onChange={(e) => set("link", e.target.value)} />
              </div>
              <div>
                <label>Location</label>
                <input type="text" value={form.location}
                  onChange={(e) => set("location", e.target.value)} />
              </div>
              <div>
                <label>Visa Sponsorship</label>
                <select value={form.sponsorship_status}
                  onChange={(e) => set("sponsorship_status", e.target.value)}>
                  {SPONSORSHIP.map((s) => <option key={s}>{s}</option>)}
                </select>
              </div>
            </React.Fragment>
          )}
          <div>
            <label>Status</label>
            <select value={form.status} onChange={(e) => set("status", e.target.value)}>
              {STATUSES.map((s) => <option key={s}>{s}</option>)}
            </select>
          </div>
          <div>
            <label>Date Applied</label>
            <input type="date" value={form.date_applied || ""}
              onChange={(e) => set("date_applied", e.target.value)} />
          </div>
          {isEdit && (
            <div className="full">
              <label>Response</label>
              <input type="text" value={form.response}
                onChange={(e) => set("response", e.target.value)} />
            </div>
          )}
          <div className="full">
            <label>Notes</label>
            <textarea rows="3" value={form.notes}
              onChange={(e) => set("notes", e.target.value)} />
          </div>
        </div>
        <div className="modal-actions">
          <button className="btn ghost" onClick={onClose}>Cancel</button>
          <button className="btn" onClick={save}>{isEdit ? "Save" : "Add"}</button>
        </div>
      </div>
    </div>
  );
}

// --- Applications table -----------------------------------------------------
function Applications({ reload, showToast }) {
  const [apps, setApps] = useState([]);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [editing, setEditing] = useState(undefined); // undefined=closed

  const load = useCallback(async () => {
    const q = new URLSearchParams();
    if (search) q.set("search", search);
    if (statusFilter) q.set("status", statusFilter);
    const data = await api("/api/applications?" + q.toString());
    setApps(data);
  }, [search, statusFilter]);

  useEffect(() => { load(); }, [load]);

  async function remove(id) {
    if (!confirm("Delete this application?")) return;
    await api(`/api/applications/${id}`, { method: "DELETE" });
    showToast("Deleted");
    load(); reload();
  }

  async function addFollowUp(app) {
    const days = 7;
    const due = new Date(Date.now() + days * 864e5).toISOString().slice(0, 10);
    await api("/api/followups", {
      method: "POST",
      body: JSON.stringify({ application_id: app.id, due_date: due, status: "Pending" }),
    });
    showToast("Follow-up scheduled in 7 days");
    reload();
  }

  return (
    <div className="section">
      <div className="toolbar">
        <input type="text" placeholder="Search title..." value={search}
          onChange={(e) => setSearch(e.target.value)} />
        <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
          <option value="">All statuses</option>
          {STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
        <div style={{ flex: 1 }} />
        <button className="btn" onClick={() => setEditing(null)}>+ Add Application</button>
      </div>
      <table>
        <thead>
          <tr>
            <th>Company</th><th>Position</th><th>Status</th>
            <th>Sponsorship</th><th>Applied</th><th className="right">Ageing</th>
            <th className="right">Actions</th>
          </tr>
        </thead>
        <tbody>
          {apps.map((a) => (
            <tr key={a.id}>
              <td>{a.job.company ? a.job.company.name : "—"}</td>
              <td>{a.job.title}</td>
              <td><span className={"badge " + badgeClass(a.status)}>{a.status}</span></td>
              <td className="muted">{a.job.sponsorship_status}</td>
              <td className="muted">{a.date_applied || "—"}</td>
              <td className="right">
                <span className={a.ageing != null && a.ageing >= 7 ? "aging-warn" : "muted"}>
                  {a.ageing != null ? a.ageing + "d" : "—"}
                </span>
              </td>
              <td className="right">
                <button className="btn ghost" onClick={() => setEditing(a)}>Edit</button>{" "}
                <button className="btn secondary" onClick={() => addFollowUp(a)}>Follow-up</button>{" "}
                <button className="btn danger" onClick={() => remove(a.id)}>Del</button>
              </td>
            </tr>
          ))}
          {apps.length === 0 && (
            <tr><td colSpan="7" className="empty">No applications yet. Add one or import your Excel tracker.</td></tr>
          )}
        </tbody>
      </table>
      {editing !== undefined && (
        <AppModal initial={editing} showToast={showToast}
          onClose={() => setEditing(undefined)}
          onSaved={() => { load(); reload(); }} />
      )}
    </div>
  );
}

// --- Follow-ups -------------------------------------------------------------
function FollowUps({ reload, showToast }) {
  const [items, setItems] = useState([]);
  const load = useCallback(async () => {
    setItems(await api("/api/followups?pending_only=true"));
  }, []);
  useEffect(() => { load(); }, [load]);

  async function markDone(id) {
    await api(`/api/followups/${id}`, {
      method: "PATCH", body: JSON.stringify({ status: "Done" }),
    });
    showToast("Follow-up marked done");
    load(); reload();
  }
  const today = new Date().toISOString().slice(0, 10);

  return (
    <div className="section">
      <h2>Pending Follow-ups</h2>
      <table>
        <thead><tr><th>Due</th><th>Note</th><th className="right">Action</th></tr></thead>
        <tbody>
          {items.map((f) => (
            <tr key={f.id}>
              <td className={f.due_date <= today ? "aging-warn" : ""}>{f.due_date}</td>
              <td className="muted">{f.note || "Follow up on application"}</td>
              <td className="right"><button className="btn secondary" onClick={() => markDone(f.id)}>Done</button></td>
            </tr>
          ))}
          {items.length === 0 && <tr><td colSpan="3" className="empty">No pending follow-ups.</td></tr>}
        </tbody>
      </table>
    </div>
  );
}

// --- Import / Export --------------------------------------------------------
function DataTools({ reload, showToast }) {
  const [busy, setBusy] = useState(false);
  async function onImport(e) {
    const file = e.target.files[0];
    if (!file) return;
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await fetch("/api/excel/import", { method: "POST", body: fd });
      if (!res.ok) throw new Error((await res.json()).detail);
      const r = await res.json();
      let msg = `Imported ${r.imported}, ${r.duplicates} duplicates skipped`;
      if (r.credential_columns_ignored) msg += " (credential column ignored)";
      showToast(msg);
      reload();
    } catch (err) {
      showToast("Import failed: " + err.message);
    } finally {
      setBusy(false);
      e.target.value = "";
    }
  }
  return (
    <div className="section">
      <h2>Import / Export</h2>
      <div className="pill-note">
        Import your existing Excel tracker. Any username/password column is ignored on purpose —
        this app never stores portal credentials.
      </div>
      <div className="toolbar">
        <label className="btn secondary" style={{ cursor: "pointer" }}>
          {busy ? "Importing..." : "Import Excel"}
          <input type="file" accept=".xlsx,.xlsm" style={{ display: "none" }}
            onChange={onImport} disabled={busy} />
        </label>
        <a className="btn" href="/api/excel/export">Download Excel</a>
      </div>

      <h2 style={{ marginTop: 28 }}>H-1B Sponsor Data (DOL LCA)</h2>
      <div className="pill-note">
        Loads public DOL Labor Condition Application disclosure data to build a
        sponsor database. This shows <strong>filing history</strong> — it does
        not guarantee a company will sponsor a specific role. DOL sometimes
        blocks automated downloads; if that happens, download the file manually
        from the DOL performance page and use "Import DOL File".
      </div>
      <DolTools showToast={showToast} />

      <h2 style={{ marginTop: 28 }}>E-Verify employers (OPT / STEM OPT)</h2>
      <div className="pill-note">
        Employers must be enrolled in E-Verify to hire on the STEM OPT extension. This reads the official
        E-Verify Employer Search on e-verify.gov (about 1.27 million employers) in the background, which takes
        around 8 minutes. The daily run refreshes it weekly. Progress shows in the import list above.
      </div>
      <div className="toolbar">
        <button className="btn secondary" onClick={async () => {
          try { await api("/api/sponsors/everify/import", { method: "POST" }); showToast("E-Verify import started (about 8 minutes)"); }
          catch (e) { showToast("Error: " + e.message); }
        }}>Refresh E-Verify list</button>
      </div>
    </div>
  );
}

// --- DOL H-1B tools ---------------------------------------------------------
function DolTools({ showToast }) {
  const [ingests, setIngests] = useState([]);
  const [busy, setBusy] = useState(false);
  const [url, setUrl] = useState("");

  const load = useCallback(async () => {
    try { setIngests(await api("/api/h1b/ingests")); } catch (e) {}
  }, []);
  useEffect(() => {
    load();
    const t = setInterval(load, 3000); // poll while a job runs
    return () => clearInterval(t);
  }, [load]);

  async function startDownload() {
    setBusy(true);
    try {
      await api("/api/h1b/download", {
        method: "POST",
        body: JSON.stringify({ url: url || null }),
      });
      showToast("DOL download started (runs in background)");
      load();
    } catch (e) {
      showToast("Error: " + e.message);
    } finally {
      setBusy(false);
    }
  }

  async function onImportFile(e, endpoint, label) {
    const file = e.target.files[0];
    if (!file) return;
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await fetch(endpoint, { method: "POST", body: fd });
      if (!res.ok) throw new Error((await res.json()).detail);
      const r = await res.json();
      showToast(r.message || (label + " imported"));
      load();
    } catch (err) {
      showToast("Import failed: " + err.message);
    } finally {
      setBusy(false);
      e.target.value = "";
    }
  }

  return (
    <div>
      <div className="toolbar">
        <input type="text" style={{ flex: 1, minWidth: 260 }}
          placeholder="DOL file URL (optional — uses default if blank)"
          value={url} onChange={(e) => setUrl(e.target.value)} />
        <button className="btn" onClick={startDownload} disabled={busy}>
          Auto-download & Import
        </button>
        <label className="btn secondary" style={{ cursor: "pointer" }}>
          Import DOL File
          <input type="file" accept=".xlsx,.csv,.txt" style={{ display: "none" }}
            onChange={(e) => onImportFile(e, "/api/h1b/import-file", "DOL file")}
            disabled={busy} />
        </label>
        <label className="btn secondary" style={{ cursor: "pointer" }}>
          Import USCIS File
          <input type="file" accept=".csv,.txt,.xlsx" style={{ display: "none" }}
            onChange={(e) => onImportFile(e, "/api/h1b/uscis/import-file", "USCIS file")}
            disabled={busy} />
        </label>
      </div>
      <div className="pill-note">
        <strong>USCIS H-1B Employer Data Hub</strong> is the other official
        source (actual petition approvals/denials). Download a fiscal-year CSV
        from the USCIS Employer Data Hub Files page and use "Import USCIS File".
        Note: h1bgrader.com and similar sites are built on this same public DOL +
        USCIS data, but they block scraping — so we use the primary sources
        directly.
      </div>
      {ingests.length > 0 && (
        <table>
          <thead><tr><th>Status</th><th>File</th><th>Rows</th><th>Companies</th><th>Message</th></tr></thead>
          <tbody>
            {ingests.map((i) => (
              <tr key={i.id}>
                <td><span className={"badge " + (i.status === "done" ? "interview" : i.status === "error" ? "rejected" : "applied")}>{i.status}</span></td>
                <td className="muted">{i.filename || "—"}</td>
                <td>{i.rows_read}</td>
                <td>{i.companies_upserted}</td>
                <td className="muted">{i.message || ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

// --- Sponsors tab -----------------------------------------------------------
function scoreClass(score) {
  if (score >= 70) return "green";
  if (score >= 40) return "amber";
  return "";
}

function Sponsors({ showToast }) {
  const [rows, setRows] = useState([]);
  const [search, setSearch] = useState("");
  const [recentOnly, setRecentOnly] = useState(false);
  const [links, setLinks] = useState(null); // {company, career, jobs}

  const load = useCallback(async () => {
    const q = new URLSearchParams();
    if (search) q.set("search", search);
    if (recentOnly) q.set("recent_only", "true");
    try { setRows(await api("/api/sponsors?" + q.toString())); }
    catch (e) { showToast("Error: " + e.message); }
  }, [search, recentOnly]);
  useEffect(() => { load(); }, [load]);

  async function showLinks(company, role) {
    const chosen = role || "Cybersecurity";
    const career = await api(`/api/sponsors/${company.id}/career-links`);
    const jobs = await api(
      `/api/sponsors/${company.id}/job-links?role=${encodeURIComponent(chosen)}`
    );
    setLinks({ company, career, jobs, role: chosen });
  }

  return (
    <div className="section">
      <h2>H-1B Sponsors (approval history)</h2>
      <div className="pill-note">
        Ranked by a 0–100 signal from H-1B petition volume + recency + approval
        rate (DOL LCA filings and USCIS approvals). Higher means a stronger H-1B
        <em> history</em>, not a guarantee for any specific role. Use "Links" to
        find each sponsor's careers page and search their open jobs.
      </div>
      <div className="toolbar">
        <input type="text" placeholder="Search company..." value={search}
          onChange={(e) => setSearch(e.target.value)} />
        <label style={{ display: "flex", alignItems: "center", gap: 6, margin: 0 }}>
          <input type="checkbox" checked={recentOnly}
            onChange={(e) => setRecentOnly(e.target.checked)} /> Recently sponsoring only
        </label>
      </div>
      <table>
        <thead>
          <tr>
            <th>Company</th><th className="right">Score</th><th className="right">Approvals</th>
            <th className="right">Recent</th><th className="right">Last FY</th>
            <th>E-Verify</th><th className="right">Find Jobs</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((c) => (
            <tr key={c.id}>
              <td>{c.name}</td>
              <td className="right"><span className={"value " + scoreClass(c.sponsorship_score)} style={{ fontSize: 15, fontWeight: 700 }}>{c.sponsorship_score}</span></td>
              <td className="right muted">{((c.uscis_initial_approvals || 0) + (c.uscis_continuing_approvals || 0)) || c.h1b_filings_total}</td>
              <td className="right muted">{c.h1b_filings_recent || "—"}</td>
              <td className="right muted">{c.uscis_last_fiscal_year || c.h1b_last_filing_year || "—"}</td>
              <td>{c.everify_status === "Open" ? <span className="badge applied" title={`Matched E-Verify employer: ${c.everify_name}`}>E-Verify</span> : <span className="muted">{c.everify_status || "—"}</span>}</td>
              <td className="right"><button className="btn secondary" onClick={() => showLinks(c)}>Links</button></td>
            </tr>
          ))}
          {rows.length === 0 && (
            <tr><td colSpan="7" className="empty">No sponsors yet. Load DOL data from the Data tab.</td></tr>
          )}
        </tbody>
      </table>
      {links && (
        <div className="modal-overlay" onClick={() => setLinks(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <h3>{links.company.name}</h3>
            <p className="muted" style={{ fontSize: 13 }}>
              Top titles: {links.company.h1b_top_titles || "—"}<br />
              Top states: {links.company.h1b_top_states || "—"}<br />
              USCIS approvals: {(links.company.uscis_initial_approvals || 0) + (links.company.uscis_continuing_approvals || 0)}
              {" "}(denials: {(links.company.uscis_initial_denials || 0) + (links.company.uscis_continuing_denials || 0)})
              {links.company.uscis_last_fiscal_year ? `, last FY ${links.company.uscis_last_fiscal_year}` : ""}
            </p>
            <h4>Find their careers page</h4>
            {links.career.map((q, i) => (
              <div key={i} style={{ marginBottom: 6 }}>
                <a className="btn ghost" href={q.url} target="_blank" rel="noreferrer">{q.label}</a>
              </div>
            ))}
            <h4>Jobs at this company</h4>
            <div style={{ marginBottom: 10 }}>
              <label>Role to search for</label>
              <select value={links.role}
                onChange={(e) => showLinks(links.company, e.target.value)}>
                {["Cybersecurity", "Cybersecurity Analyst", "SOC Analyst",
                  "Security Engineer", "Cloud Security Engineer",
                  "Information Security Analyst", "Incident Response Analyst",
                  "DevSecOps Engineer", "Network Security Engineer"]
                  .map((r) => <option key={r}>{r}</option>)}
              </select>
            </div>
            {links.jobs.map((q, i) => (
              <div key={i} style={{ marginBottom: 6 }}>
                <a className="btn ghost" href={q.url} target="_blank" rel="noreferrer">{q.label}</a>
              </div>
            ))}
            <div className="modal-actions">
              <button className="btn" onClick={() => setLinks(null)}>Close</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

// --- Jobs tab (live ATS postings + bulletin search) -------------------------
const JOB_STATUSES = [
  "Applied", "Saved", "Ready to Apply", "Under Review", "Recruiter Contacted",
  "Interview", "Technical Interview", "Final Interview", "Offer",
  "Rejected", "Withdrawn", "No Response", "Closed",
];

function Jobs({ reload, showToast }) {
  const [jobs, setJobs] = useState([]);
  const [search, setSearch] = useState("");
  const [onlyUnapplied, setOnlyUnapplied] = useState(true);
  const [entryOnly, setEntryOnly] = useState(false);
  const [remoteOnly, setRemoteOnly] = useState(false);
  const [includeSponsors, setIncludeSponsors] = useState(false);
  const [busy, setBusy] = useState(false);
  const [fetchRun, setFetchRun] = useState(null);

  // Bulletin (Google-dork) search state.
  const [options, setOptions] = useState({ roles: [], targets: [] });
  const [role, setRole] = useState("SOC Analyst");
  const [locationMode, setLocationMode] = useState("any"); // remote|onsite|any
  const [exclusions, setExclusions] = useState("jobgether");
  const [selectedTargets, setSelectedTargets] = useState([]);
  const [queries, setQueries] = useState([]);

  const load = useCallback(async () => {
    const q = new URLSearchParams();
    if (search) q.set("search", search);
    if (onlyUnapplied) q.set("only_unapplied", "true");
    try { setJobs(await api("/api/jobs?" + q.toString())); }
    catch (e) { showToast("Error: " + e.message); }
  }, [search, onlyUnapplied]);
  useEffect(() => { load(); }, [load]);

  useEffect(() => {
    api("/api/discover/options").then((o) => {
      setOptions(o);
      if (o.roles && o.roles.length) setRole(o.roles[0]);
    }).catch(() => {});
  }, []);

  async function fetchJobs() {
    setBusy(true);
    setFetchRun(null);
    try {
      const run = await api("/api/jobs/fetch", {
        method: "POST",
        body: JSON.stringify({
          entry_only: entryOnly, remote_only: remoteOnly,
          include_sponsors: includeSponsors,
        }),
      });
      showToast("Fetching live jobs in the background...");
      pollRun(run.id);
    } catch (e) {
      showToast("Error: " + e.message);
      setBusy(false);
    }
  }

  function pollRun(id) {
    const tick = async () => {
      try {
        const r = await api(`/api/jobs/fetch/${id}`);
        setFetchRun(r);
        if (r.status === "done" || r.status === "error") {
          setBusy(false);
          if (r.status === "done") {
            showToast(`Done: ${r.cyber_matched} cyber roles, added ${r.inserted}`);
            load();
          } else {
            showToast("Fetch error: " + (r.message || "unknown"));
          }
          return;
        }
      } catch (e) { /* keep polling */ }
      setTimeout(tick, 2000);
    };
    tick();
  }

  async function generateLinks() {
    try {
      const body = {
        role,
        location_mode: locationMode,
        exclusions: exclusions.split(",").map((s) => s.trim()).filter(Boolean),
        targets: selectedTargets,
      };
      setQueries(await api("/api/discover/queries", {
        method: "POST", body: JSON.stringify(body),
      }));
    } catch (e) {
      showToast("Error: " + e.message);
    }
  }

  function toggleTarget(key) {
    setSelectedTargets((prev) =>
      prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key]);
  }

  async function apply(job, status) {
    try {
      await api(`/api/jobs/${job.id}/apply`, {
        method: "POST", body: JSON.stringify({ status }),
      });
      showToast(`Added to tracker as "${status}"`);
      load(); reload();
    } catch (e) {
      showToast("Error: " + e.message);
    }
  }

  function sponsorBadge(status) {
    if (status === "Confirmed Yes") return "interview";
    if (status === "Currently Sponsoring" || status === "Previously Sponsored") return "applied";
    return "saved";
  }

  return (
    <div>
      <div className="section">
        <h2>Jobs — live cybersecurity roles (company career boards)</h2>
        <div className="pill-note">
          Pulls <strong>currently-open</strong> cybersecurity jobs directly from
          company career boards via their official ATS APIs
          (Greenhouse, Lever, Ashby). Closed roles never appear. Every job links
          straight to the company's own application page. Set a job's status
          (Applied, Saved, Closed, Rejected, Interview...) to add it to your
          tracker.
        </div>
        <div className="toolbar">
          <button className="btn" onClick={fetchJobs} disabled={busy}>
            {busy ? "Fetching..." : "Fetch Live Jobs"}
          </button>
          <label style={{ display: "flex", alignItems: "center", gap: 6, margin: 0 }}>
            <input type="checkbox" checked={entryOnly}
              onChange={(e) => setEntryOnly(e.target.checked)} /> Entry-level only
          </label>
          <label style={{ display: "flex", alignItems: "center", gap: 6, margin: 0 }}>
            <input type="checkbox" checked={remoteOnly}
              onChange={(e) => setRemoteOnly(e.target.checked)} /> Remote only
          </label>
          <label style={{ display: "flex", alignItems: "center", gap: 6, margin: 0 }}>
            <input type="checkbox" checked={includeSponsors}
              onChange={(e) => setIncludeSponsors(e.target.checked)} /> Include H-1B sponsors
          </label>
          <div style={{ flex: 1 }} />
          <input type="text" placeholder="Search title..." value={search}
            onChange={(e) => setSearch(e.target.value)} />
          <label style={{ display: "flex", alignItems: "center", gap: 6, margin: 0 }}>
            <input type="checkbox" checked={onlyUnapplied}
              onChange={(e) => setOnlyUnapplied(e.target.checked)} /> Hide tracked
          </label>
        </div>
        {fetchRun && fetchRun.status !== "done" && (
          <div className="pill-note">
            Fetch status: <strong>{fetchRun.status}</strong> — queried{" "}
            {fetchRun.companies_queried} companies, {fetchRun.cyber_matched} cyber
            roles found, {fetchRun.inserted} added so far.
          </div>
        )}
        <table>
          <thead>
            <tr>
              <th>Company</th><th>Title</th><th>Location</th>
              <th>Sponsorship</th><th>Posted</th><th className="right">Actions</th>
            </tr>
          </thead>
          <tbody>
            {jobs.map((j) => (
              <tr key={j.id}>
                <td>{j.company ? j.company.name : "—"}</td>
                <td>{j.title}</td>
                <td className="muted">{j.location || "—"}</td>
                <td><span className={"badge " + sponsorBadge(j.sponsorship_status)}>{j.sponsorship_status}</span></td>
                <td className="muted">{j.date_discovered || "—"}</td>
                <td className="right">
                  {j.job_url && (
                    <a className="btn ghost" href={j.job_url} target="_blank" rel="noreferrer">Open</a>
                  )}{" "}
                  <select defaultValue=""
                    onChange={(e) => { if (e.target.value) { apply(j, e.target.value); e.target.value = ""; } }}
                    title="Add to tracker with this status">
                    <option value="" disabled>Set status…</option>
                    {JOB_STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
                  </select>
                </td>
              </tr>
            ))}
            {jobs.length === 0 && (
              <tr><td colSpan="6" className="empty">No jobs yet. Click "Fetch Live Jobs".</td></tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="section">
        <h2>Find more jobs — bulletin search (remote &amp; on-site USA)</h2>
        <div className="pill-note">
          Generates ready-to-click search links across ATS platforms (the
          bulletin / Google-dork method). Pick a role and location mode, then
          open the links to browse real postings and apply. On-site targets
          jobs in the United States and excludes remote-only listings.
        </div>
        <div className="form-grid">
          <div>
            <label>Role</label>
            <select value={role} onChange={(e) => setRole(e.target.value)}>
              {options.roles.map((r) => <option key={r}>{r}</option>)}
            </select>
          </div>
          <div>
            <label>Location</label>
            <select value={locationMode} onChange={(e) => setLocationMode(e.target.value)}>
              <option value="any">Any (remote or on-site)</option>
              <option value="remote">Remote</option>
              <option value="onsite">On-site (USA)</option>
            </select>
          </div>
          <div className="full">
            <label>Exclusions (comma-separated)</label>
            <input type="text" value={exclusions}
              onChange={(e) => setExclusions(e.target.value)} />
          </div>
          <div className="full">
            <label>ATS targets (none = all)</label>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
              {options.targets.map((t) => (
                <button key={t.key}
                  className={"tab " + (selectedTargets.includes(t.key) ? "active" : "")}
                  onClick={() => toggleTarget(t.key)}>{t.label}</button>
              ))}
            </div>
          </div>
        </div>
        <div className="toolbar" style={{ marginTop: 14 }}>
          <button className="btn" onClick={generateLinks}>Generate Search Links</button>
        </div>
        {queries.length > 0 && (
          <table>
            <thead><tr><th>Platform</th><th>Query</th><th className="right">Open</th></tr></thead>
            <tbody>
              {queries.map((q, i) => (
                <tr key={i}>
                  <td>{q.label}</td>
                  <td className="muted" style={{ fontFamily: "monospace", fontSize: 12 }}>{q.query}</td>
                  <td className="right"><a className="btn secondary" href={q.url} target="_blank" rel="noreferrer">Search</a></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

// --- Resume / ATS match tab -------------------------------------------------
function ResumeMatch({ showToast }) {
  const [resume, setResume] = useState("");
  const [jd, setJd] = useState("");
  const [result, setResult] = useState(null);
  const [tailored, setTailored] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api("/api/profile").then((r) => setResume(r.profile.resume_text || "")).catch(() => {});
  }, []);

  async function saveResume() {
    try {
      await api("/api/profile", { method: "PUT", body: JSON.stringify({ resume_text: resume }) });
      showToast("Master resume saved to your profile");
    } catch (e) {
      showToast("Error: " + e.message);
    }
  }

  async function run() {
    if (!resume.trim() || !jd.trim()) {
      showToast("Paste both your resume and the job description");
      return;
    }
    setBusy(true);
    try {
      const [m, t] = await Promise.all([
        api("/api/resume/match", {
          method: "POST", body: JSON.stringify({ resume, job_description: jd }),
        }),
        api("/api/resume/tailor", {
          method: "POST", body: JSON.stringify({ resume, job_description: jd }),
        }),
      ]);
      setResult(m);
      setTailored(t);
    } catch (e) {
      showToast("Error: " + e.message);
    } finally {
      setBusy(false);
    }
  }

  function copyTailored() {
    navigator.clipboard.writeText(tailored.tailored_resume).then(
      () => showToast("Tailored resume copied"),
      () => showToast("Copy failed — select and copy manually")
    );
  }

  function scoreColor(v) {
    if (v >= 75) return "green";
    if (v >= 50) return "amber";
    return "red";
  }

  return (
    <div className="section">
      <h2>Resume Tailoring &amp; ATS Match</h2>
      <div className="pill-note">
        Save your master resume once. Each time you paste a job description and
        click <strong>Tailor Resume</strong>, it rewrites your resume — adding a
        JD-targeted summary and a Core Competencies block that naturally weaves
        in the keywords you already back up, to raise your ATS score. Keywords
        the JD wants that aren't in your resume are listed separately as
        "consider adding" — <strong>never fabricated</strong> into your
        experience.
      </div>
      <div className="form-grid">
        <div>
          <label>Master Resume (plain text)</label>
          <textarea rows="12" value={resume}
            onChange={(e) => setResume(e.target.value)}
            placeholder="Paste your full resume text once..." />
          <button className="btn ghost" style={{ marginTop: 6 }} onClick={saveResume}>
            Save as master resume
          </button>
        </div>
        <div>
          <label>Job Description</label>
          <textarea rows="12" value={jd}
            onChange={(e) => setJd(e.target.value)}
            placeholder="Paste the job description..." />
          <button className="btn" style={{ marginTop: 6 }} onClick={run} disabled={busy}>
            {busy ? "Working..." : "Tailor Resume"}
          </button>
        </div>
      </div>

      {result && tailored && (
        <div style={{ marginTop: 20 }}>
          <div className="cards">
            <div className="card">
              <div className="label">ATS Before</div>
              <div className={"value " + scoreColor(tailored.before_score)}>{tailored.before_score}%</div>
            </div>
            <div className="card">
              <div className="label">ATS After (tailored)</div>
              <div className={"value " + scoreColor(tailored.after_score)}>{tailored.after_score}%</div>
            </div>
            <div className="card">
              <div className="label">Skills Matched</div>
              <div className={"value " + scoreColor(result.skills_match)}>{result.matched_skills.length}/{result.jd_skills.length}</div>
            </div>
          </div>

          <h4 style={{ marginTop: 16 }}>Tailored resume (review, edit, then use)</h4>
          <textarea rows="20" value={tailored.tailored_resume} readOnly
            style={{ width: "100%", fontFamily: "monospace", fontSize: 12 }} />
          <div className="toolbar" style={{ marginTop: 8 }}>
            <button className="btn secondary" onClick={copyTailored}>Copy Tailored Resume</button>
          </div>

          <div className="form-grid" style={{ marginTop: 12 }}>
            <div>
              <h4 style={{ color: "var(--green)" }}>Woven in ({tailored.injected_keywords.length})</h4>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                {tailored.injected_keywords.map((s) => (
                  <span key={s} className="badge interview">{s}</span>
                ))}
                {tailored.injected_keywords.length === 0 && <span className="muted">None yet — add more real skills to your resume</span>}
              </div>
            </div>
            <div>
              <h4 style={{ color: "var(--amber)" }}>Consider adding — only if genuinely true ({tailored.gap_keywords.length})</h4>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                {tailored.gap_keywords.map((s) => (
                  <span key={s} className="badge saved">{s}</span>
                ))}
                {tailored.gap_keywords.length === 0 && <span className="muted">None — great coverage</span>}
              </div>
            </div>
          </div>

          {tailored.notes.map((n, i) => (
            <div key={i} className="pill-note" style={{ marginTop: 8 }}>{n}</div>
          ))}
        </div>
      )}
    </div>
  );
}

// --- Outreach tab -----------------------------------------------------------
const OUTREACH_KINDS = [
  { key: "recruiter_email", label: "Recruiter Email" },
  { key: "referral_request", label: "Referral Request" },
  { key: "follow_up", label: "Follow-up Email" },
  { key: "linkedin_connection", label: "LinkedIn Connection Note" },
  { key: "linkedin_message", label: "LinkedIn Message" },
  { key: "cover_letter", label: "Cover Letter" },
];

function Outreach({ showToast }) {
  const [form, setForm] = useState(() => ({
    kind: "recruiter_email",
    company: "",
    role: "",
    contact_name: "",
    your_name: localStorage.getItem("yourName") || "",
    your_background: localStorage.getItem("yourBackground") || "",
    highlight: "",
    shared_context: "",
  }));
  const [draft, setDraft] = useState(null);
  const set = (k, v) => setForm({ ...form, [k]: v });

  async function generate() {
    try {
      localStorage.setItem("yourName", form.your_name);
      localStorage.setItem("yourBackground", form.your_background);
      setDraft(await api("/api/outreach/draft", {
        method: "POST", body: JSON.stringify(form),
      }));
    } catch (e) {
      showToast("Error: " + e.message);
    }
  }

  function copy() {
    const text = draft.subject ? draft.subject + "\n\n" + draft.body : draft.body;
    navigator.clipboard.writeText(text).then(
      () => showToast("Copied to clipboard"),
      () => showToast("Copy failed — select and copy manually")
    );
  }

  return (
    <div className="section">
      <h2>Outreach Drafts</h2>
      <div className="pill-note">
        Generates a first draft you review and send yourself. Nothing is sent
        automatically. Fill in your real details — the templates never invent
        experience. For LinkedIn, send manually (automation violates their
        terms).
      </div>
      <div className="form-grid">
        <div>
          <label>Type</label>
          <select value={form.kind} onChange={(e) => set("kind", e.target.value)}>
            {OUTREACH_KINDS.map((k) => <option key={k.key} value={k.key}>{k.label}</option>)}
          </select>
        </div>
        <div>
          <label>Company</label>
          <input type="text" value={form.company} onChange={(e) => set("company", e.target.value)} />
        </div>
        <div>
          <label>Role</label>
          <input type="text" value={form.role} onChange={(e) => set("role", e.target.value)} />
        </div>
        <div>
          <label>Contact name</label>
          <input type="text" value={form.contact_name} onChange={(e) => set("contact_name", e.target.value)} />
        </div>
        <div>
          <label>Your name</label>
          <input type="text" value={form.your_name} onChange={(e) => set("your_name", e.target.value)} />
        </div>
        <div>
          <label>Your background</label>
          <input type="text" value={form.your_background}
            placeholder="Master's in Cybersecurity at UMD"
            onChange={(e) => set("your_background", e.target.value)} />
        </div>
        <div className="full">
          <label>One real highlight (accomplishment / skill)</label>
          <input type="text" value={form.highlight}
            placeholder="I built a SOC lab using Splunk and automated detection with Python"
            onChange={(e) => set("highlight", e.target.value)} />
        </div>
        <div className="full">
          <label>Shared context (optional — alumni, mutual connection, event)</label>
          <input type="text" value={form.shared_context}
            placeholder="are both UMD alumni"
            onChange={(e) => set("shared_context", e.target.value)} />
        </div>
      </div>
      <div className="toolbar" style={{ marginTop: 14 }}>
        <button className="btn" onClick={generate}>Generate Draft</button>
      </div>

      {draft && (
        <div style={{ marginTop: 16 }}>
          {draft.subject && (
            <p><strong>Subject:</strong> {draft.subject}</p>
          )}
          <textarea rows="14" value={draft.body} readOnly
            style={{ width: "100%" }} />
          <div className="toolbar" style={{ marginTop: 8 }}>
            <button className="btn secondary" onClick={copy}>Copy</button>
          </div>
        </div>
      )}
    </div>
  );
}

// --- Today tab (curated daily list) -----------------------------------------
function copyText(text, showToast) {
  navigator.clipboard.writeText(text).then(
    () => showToast("Copied"),
    () => showToast("Copy failed — select and copy manually")
  );
}

// H-1B / E-Verify / startup chips for a company.
function AuthBadges({ company }) {
  const chips = [];
  if (company.sponsorship_score >= 40) chips.push(["H-1B", "interview", "Has sponsored H-1B visas (USCIS/DOL data)"]);
  if (company.everify === "Open") chips.push(["E-Verify", "applied",
    `Enrolled in E-Verify as "${company.everify_name}": can hire on OPT / STEM OPT. Matched by name, so double-check short or common names.`]);
  if (company.startup) chips.push([company.startup, "offer", "Startup"]);
  if (!chips.length) return null;
  return (
    <div style={{ display: "flex", gap: 4, marginTop: 4, flexWrap: "wrap" }}>
      {chips.map(([label, cls, title]) => <span key={label} className={"badge " + cls} title={title}>{label}</span>)}
    </div>
  );
}

function pickBadge(status) {
  return { new: "saved", tailored: "applied", applied: "interview", skipped: "rejected" }[status] || "saved";
}

function PickDetail({ pick, onClose, showToast, onAutofill }) {
  const [view, setView] = useState(pick.tailored_resume ? "resume" : "referrals");
  const views = [
    ["resume", "Tailored resume"], ["referrals", "Referrals & outreach"],
    ["cover", "Cover letter"], ["jd", "Job description"], ["score", "Why this job"],
  ];
  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal wide" onClick={(e) => e.stopPropagation()}>
        <h3 style={{ marginBottom: 4 }}>{pick.job.title}</h3>
        <div className="muted" style={{ marginBottom: 14 }}>
          {pick.company.name} · {pick.job.location || "Location not listed"}
        </div>
        <div className="tabs">
          {views.map(([k, label]) => (
            <button key={k} className={"tab " + (view === k ? "active" : "")}
              onClick={() => setView(k)}>{label}</button>
          ))}
        </div>

        {view === "resume" && (pick.tailored_resume ? (
          <div>
            <div className="toolbar">
              <span>ATS match: <strong>{pick.ats_before ?? "—"}%</strong> → <strong className="green-text">{pick.ats_after ?? "—"}%</strong></span>
              <div style={{ flex: 1 }} />
              {pick.has_resume && <a className="btn secondary" href={`/api/daily/${pick.id}/resume`}>Download .docx</a>}
              <button className="btn ghost" onClick={() => copyText(pick.tailored_resume, showToast)}>Copy text</button>
            </div>
            <pre className="doc">{pick.tailored_resume}</pre>
          </div>
        ) : (
          <div className="empty">Not tailored yet. Click "Tailor with Claude" on the Today tab.</div>
        ))}

        {view === "referrals" && (
          <div>
            {pick.referrals.map((r, i) => (
              <div key={i} className="ref-card">
                <div className="toolbar" style={{ marginBottom: 6 }}>
                  <strong>{r.name || "Someone on the team"}</strong>
                  <span className="badge saved">{r.kind}</span>
                  <span className="muted" style={{ fontSize: 13 }}>{r.title || ""}</span>
                  <div style={{ flex: 1 }} />
                  {r.linkedin_url && <a className="btn ghost" href={r.linkedin_url} target="_blank" rel="noreferrer">Open profile</a>}
                  <button className="btn secondary" onClick={() => copyText(r.message, showToast)}>Copy message</button>
                </div>
                <pre className="doc small">{r.message}</pre>
              </div>
            ))}
            <h4>Find more people at {pick.company.name}</h4>
            <div className="pill-note">These open a Google search of public LinkedIn profiles. Send messages yourself from LinkedIn.</div>
            {pick.search_links.map((q, i) => (
              <div key={i} style={{ marginBottom: 6 }}>
                <a className="btn ghost" href={q.url} target="_blank" rel="noreferrer">{q.label}</a>
              </div>
            ))}
          </div>
        )}

        {view === "cover" && (pick.cover_letter ? (
          <div>
            <div className="toolbar"><button className="btn secondary" onClick={() => copyText(pick.cover_letter, showToast)}>Copy</button></div>
            <pre className="doc">{pick.cover_letter}</pre>
          </div>
        ) : <div className="empty">No cover letter yet. Claude writes one when it tailors this job.</div>)}

        {view === "jd" && <pre className="doc">{pick.job.description || "No description stored for this posting. Open the posting to read it."}</pre>}

        {view === "score" && (
          <div>
            <p className="muted">{pick.reasons}</p>
            <table>
              <tbody>
                {[["role", "Role fit", 20], ["seniority", "Seniority fit", 15], ["sponsor", "Work authorization (H-1B history, or E-Verify for OPT)", 30],
                  ["network", "LinkedIn network", 15], ["resume", "Resume keyword match", 15], ["fresh", "Freshness", 5]]
                  .map(([k, label, max]) => (
                    <tr key={k}><td>{label}</td><td className="right">{pick.breakdown[k] ?? 0} / {max}</td></tr>
                  ))}
                <tr><td><strong>Total</strong></td><td className="right"><strong>{pick.score}</strong></td></tr>
              </tbody>
            </table>
          </div>
        )}

        <div className="modal-actions">
          {pick.job.url && <a className="btn ghost" href={pick.job.url} target="_blank" rel="noreferrer">Open posting</a>}
          <button className="btn secondary" onClick={() => onAutofill(pick)}>Autofill application</button>
          <button className="btn" onClick={onClose}>Close</button>
        </div>
      </div>
    </div>
  );
}

function Today({ reload, showToast }) {
  const [data, setData] = useState({ date: null, days: [], picks: [] });
  const [day, setDay] = useState("");
  const [filter, setFilter] = useState("open");
  const [detail, setDetail] = useState(null);
  const [run, setRun] = useState(null);

  const load = useCallback(async () => {
    try {
      const d = await api("/api/daily" + (day ? `?date=${day}` : ""));
      setData(d);
      setDetail((cur) => cur && d.picks.find((p) => p.id === cur.id) || cur);
    } catch (e) { showToast("Error: " + e.message); }
  }, [day]);
  useEffect(() => { load(); }, [load]);

  function pollRun(id) {
    const tick = async () => {
      try {
        const r = await api(`/api/jobs/fetch/${id}`);
        setRun(r);
        if (r.status === "done" || r.status === "error") {
          showToast(r.status === "done" ? r.message : "Error: " + r.message);
          load();
          return;
        }
      } catch (e) { /* keep polling */ }
      setTimeout(tick, 2500);
    };
    tick();
  }

  async function gather() {
    const r = await api("/api/daily/gather", { method: "POST", body: JSON.stringify({ use_jobspy: true }) });
    showToast("Searching job boards — this takes a few minutes");
    pollRun(r.run_id);
  }
  async function recurate() {
    const r = await api("/api/daily/curate", { method: "POST", body: JSON.stringify({ rebuild: true }) });
    showToast(`Today's list rebuilt: ${r.count} jobs`);
    load();
  }
  async function tailor() {
    if (!confirm("Start Claude Code to tailor resumes and write outreach for today's untailored jobs? It runs in the background and can take 20-40 minutes.")) return;
    await api("/api/daily/tailor", { method: "POST" });
    showToast("Claude is tailoring in the background. Click 'Import results' when it's done.");
  }
  async function ingest() {
    const r = await api("/api/daily/ingest", { method: "POST" });
    showToast(`Imported ${r.updated} tailored jobs` + (r.missing ? `, ${r.missing} still pending` : "") + (r.errors.length ? `, ${r.errors.length} errors` : ""));
    load();
  }
  async function setStatus(p, status) {
    await api(`/api/daily/${p.id}/status`, { method: "POST", body: JSON.stringify({ status }) });
    if (status === "applied") { showToast("Marked applied and added to your tracker"); reload(); }
    load();
  }
  async function autofill(p) {
    try {
      await api(`/api/daily/${p.id}/autofill`, { method: "POST" });
      showToast("Opening the application in Edge — review it, then press Submit yourself");
    } catch (e) { showToast("Error: " + e.message); }
  }

  const isOpen = (p) => p.status === "new" || p.status === "tailored";
  const picks = data.picks.filter((p) =>
    filter === "all" ? true
      : filter === "open" ? isOpen(p)
      : filter === "everify" ? isOpen(p) && p.company.everify === "Open"
      : filter === "startup" ? isOpen(p) && !!p.company.startup
      : p.status === filter);
  const count = (s) => data.picks.filter((p) => p.status === s).length;
  const tailored = data.picks.filter((p) => p.ats_after != null);
  const avgAfter = tailored.length ? Math.round(tailored.reduce((a, p) => a + p.ats_after, 0) / tailored.length) : null;

  return (
    <div>
      <div className="cards">
        <div className="card"><div className="label">Today's jobs</div><div className="value accent">{data.picks.length}{data.target ? <span className="muted" style={{ fontSize: 16 }}> / {data.target}</span> : null}</div></div>
        <div className="card"><div className="label">Tailored</div><div className="value">{tailored.length}</div></div>
        <div className="card"><div className="label">Applied</div><div className="value green">{count("applied")}</div></div>
        <div className="card"><div className="label">Avg ATS (tailored)</div><div className="value amber">{avgAfter != null ? avgAfter + "%" : "—"}</div></div>
      </div>
      <div className="section">
        <div className="toolbar">
          <h2 style={{ margin: 0 }}>Curated jobs</h2>
          <select value={day} onChange={(e) => setDay(e.target.value)}>
            <option value="">Today</option>
            {data.days.map((d) => <option key={d} value={d}>{d}</option>)}
          </select>
          <select value={filter} onChange={(e) => setFilter(e.target.value)}>
            <option value="open">To do</option>
            <option value="everify">E-Verify / OPT</option>
            <option value="startup">Startups</option>
            <option value="all">All</option>
            <option value="applied">Applied</option>
            <option value="skipped">Skipped</option>
          </select>
          <div style={{ flex: 1 }} />
          <button className="btn ghost" onClick={gather} disabled={run && run.status === "running"}>Find new jobs</button>
          <button className="btn ghost" onClick={recurate}>Rebuild list</button>
          <button className="btn secondary" onClick={tailor}>Tailor with Claude</button>
          <button className="btn ghost" onClick={ingest}>Import results</button>
        </div>
        {data.picks.length > 0 && data.target && data.picks.length < data.target && (
          <div className="pill-note">
            Only {data.picks.length} of {data.target} today: that's every job that currently passes your
            filters (role, early-career level, years asked, US, sponsorship, clearance). Loosen them on
            the Profile tab, or click "Find new jobs" later for fresh postings.
          </div>
        )}
        {run && run.status !== "done" && run.status !== "error" && (
          <div className="pill-note">Searching: {run.companies_queried} company boards checked, {run.cyber_matched} cyber roles seen, {run.inserted} new.</div>
        )}
        <table>
          <thead>
            <tr>
              <th>#</th><th className="right">Score</th><th>Job</th><th>Why</th>
              <th className="right">ATS</th><th>Status</th><th className="right">Actions</th>
            </tr>
          </thead>
          <tbody>
            {picks.map((p) => (
              <tr key={p.id}>
                <td className="muted">{p.rank}</td>
                <td className="right"><span className={"value " + scoreClass(p.score)} style={{ fontWeight: 700 }}>{p.score}</span></td>
                <td>
                  <a href="#" onClick={(e) => { e.preventDefault(); setDetail(p); }}><strong>{p.job.title}</strong></a>
                  <div className="muted" style={{ fontSize: 13 }}>{p.company.name} · {p.job.location || "—"}</div>
                  <AuthBadges company={p.company} />
                </td>
                <td className="muted" style={{ fontSize: 12, maxWidth: 260 }}>{p.reasons}</td>
                <td className="right muted">{p.ats_after != null ? `${p.ats_before ?? "—"}→${p.ats_after}` : (p.ats_before ?? "—")}</td>
                <td><span className={"badge " + pickBadge(p.status)}>{p.status}</span></td>
                <td className="right" style={{ whiteSpace: "nowrap" }}>
                  <button className="btn ghost" onClick={() => setDetail(p)}>Details</button>{" "}
                  <button className="btn secondary" onClick={() => autofill(p)} title="Opens the form pre-filled; you press Submit">Autofill</button>{" "}
                  {p.status !== "applied" && <button className="btn" onClick={() => setStatus(p, "applied")}>Applied</button>}{" "}
                  {p.status !== "skipped" && p.status !== "applied" && <button className="btn danger" onClick={() => setStatus(p, "skipped")}>Skip</button>}
                </td>
              </tr>
            ))}
            {picks.length === 0 && (
              <tr><td colSpan="7" className="empty">
                {data.picks.length ? "Nothing in this view." : "No list for this day yet. Click \"Find new jobs\", or \"Rebuild list\" to curate from jobs already found."}
              </td></tr>
            )}
          </tbody>
        </table>
      </div>
      {detail && <PickDetail pick={detail} onClose={() => setDetail(null)} showToast={showToast} onAutofill={autofill} />}
    </div>
  );
}

// --- Startups tab ------------------------------------------------------------
function CompanyCheck() {
  const [name, setName] = useState("");
  const [r, setR] = useState(null);
  async function check() {
    if (name.trim().length < 2) return;
    setR(await api("/api/sponsors/check?name=" + encodeURIComponent(name.trim())));
  }
  return (
    <div style={{ marginTop: 6 }}>
      <label>Check any company: H-1B history and E-Verify (OPT / STEM OPT)</label>
      <div className="toolbar">
        <input type="text" placeholder="e.g. Vanta" value={name} onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && check()} />
        <button className="btn secondary" onClick={check}>Check</button>
      </div>
      {r && (
        <div className="pill-note">
          <strong>H-1B:</strong>{" "}
          {r.h1b ? `${r.h1b.name}: score ${r.h1b.score}, ${r.h1b.approvals.toLocaleString()} approvals` : "no H-1B filings found"}
          <br />
          <strong>E-Verify:</strong>{" "}
          {!r.everify_loaded ? "E-Verify list not loaded yet (Data tab → Refresh E-Verify list)"
            : r.everify ? `${r.everify.name}${r.everify.dba && r.everify.dba !== r.everify.name ? ` (DBA ${r.everify.dba})` : ""}: ${r.everify.status}, enrolled ${r.everify.enrolled || "?"}, ${r.everify.workforce || "size not reported"}`
            : "not found (it may be enrolled under a different legal name; check e-verify.gov)"}
        </div>
      )}
    </div>
  );
}

const STARTUP_ROLES = ["Security Engineer", "Security Analyst", "GRC Analyst",
  "Incident Response", "Cloud Security Engineer", "Penetration Tester"];

function Startups({ showToast }) {
  const [rows, setRows] = useState([]);
  const [search, setSearch] = useState("");
  const [everifyOnly, setEverifyOnly] = useState(false);
  const [role, setRole] = useState(STARTUP_ROLES[0]);
  const [links, setLinks] = useState([]);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    const q = new URLSearchParams();
    if (search) q.set("search", search);
    if (everifyOnly) q.set("everify_only", "true");
    try { setRows(await api("/api/sponsors/startups?" + q.toString())); }
    catch (e) { showToast("Error: " + e.message); }
  }, [search, everifyOnly]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    api("/api/sponsors/startup-links?role=" + encodeURIComponent(role)).then(setLinks).catch(() => {});
  }, [role]);

  async function refresh() {
    setBusy(true);
    try {
      const r = await api("/api/sponsors/startups/import", { method: "POST" });
      showToast(`${r.stored} hiring YC startups with US/remote roles`);
      load();
    } catch (e) { showToast("Error: " + e.message); } finally { setBusy(false); }
  }

  const ev = rows.filter((c) => c.everify_status === "Open").length;
  const h1b = rows.filter((c) => c.sponsorship_score > 0).length;
  return (
    <div>
      <div className="section">
        <h2>Startup job sites</h2>
        <div className="pill-note">
          Wellfound's terms forbid scraping and hiring.cafe has no public API, so these open a search for you.
          Turn on each site's visa-sponsorship filter. Found a startup there? Check it below.
        </div>
        <div className="toolbar">
          <select value={role} onChange={(e) => setRole(e.target.value)}>
            {STARTUP_ROLES.map((r) => <option key={r}>{r}</option>)}
          </select>
          {links.map((l, i) => <a key={i} className="btn ghost" href={l.url} target="_blank" rel="noreferrer">{l.label}</a>)}
        </div>
        <CompanyCheck />
      </div>
      <div className="section">
        <h2>YC startups that are hiring ({rows.length} · {h1b} with H-1B history · {ev} on E-Verify)</h2>
        <div className="pill-note">
          From YC's public company directory (via the open-source yc-oss feed), refreshed daily. Their
          Greenhouse / Lever / Ashby job boards are searched every day, so matching security roles show up on
          the Today tab. <strong>E-Verify</strong> means the company can hire you on OPT / STEM OPT even if it
          has never filed an H-1B.
        </div>
        <div className="toolbar">
          <input type="text" placeholder="Search startup..." value={search} onChange={(e) => setSearch(e.target.value)} />
          <label style={{ display: "flex", alignItems: "center", gap: 6, margin: 0 }}>
            <input type="checkbox" checked={everifyOnly} onChange={(e) => setEverifyOnly(e.target.checked)} /> E-Verify only
          </label>
          <div style={{ flex: 1 }} />
          <button className="btn ghost" onClick={refresh} disabled={busy}>{busy ? "Refreshing..." : "Refresh YC list"}</button>
        </div>
        <table>
          <thead><tr><th>Startup</th><th>Batch</th><th className="right">H-1B score</th><th>E-Verify</th><th className="right">Links</th></tr></thead>
          <tbody>
            {rows.map((c) => (
              <tr key={c.id}>
                <td>{c.name}</td>
                <td className="muted">{c.startup_source}</td>
                <td className="right"><span className={"value " + scoreClass(c.sponsorship_score)}>{c.sponsorship_score || "—"}</span></td>
                <td>{c.everify_status === "Open" ? <span className="badge applied" title={`Matched E-Verify employer: ${c.everify_name}`}>E-Verify</span> : <span className="muted">{c.everify_status || "not found"}</span>}</td>
                <td className="right">
                  <a className="btn ghost" target="_blank" rel="noreferrer"
                    href={`https://www.ycombinator.com/companies?query=${encodeURIComponent(c.name)}`}>YC page</a>
                </td>
              </tr>
            ))}
            {rows.length === 0 && <tr><td colSpan="5" className="empty">No startups loaded yet. Click "Refresh YC list".</td></tr>}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// --- Network tab (LinkedIn connections) -------------------------------------
function Network({ showToast }) {
  const [data, setData] = useState({ total_connections: 0, companies: [] });
  const [busy, setBusy] = useState(false);
  const [search, setSearch] = useState("");
  const [open, setOpen] = useState(null);

  const load = useCallback(async () => {
    try { setData(await api("/api/network/companies")); } catch (e) { showToast("Error: " + e.message); }
  }, []);
  useEffect(() => { load(); }, [load]);

  async function onImport(e) {
    const file = e.target.files[0];
    if (!file) return;
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await fetch("/api/network/import-linkedin", { method: "POST", body: fd });
      if (!res.ok) throw new Error((await res.json()).detail);
      const r = await res.json();
      showToast(`Imported ${r.rows} connections (${r.created} new) across ${r.companies} companies`);
      load();
    } catch (err) {
      showToast("Import failed: " + err.message);
    } finally {
      setBusy(false);
      e.target.value = "";
    }
  }

  const rows = data.companies.filter((c) => !search || c.company.toLowerCase().includes(search.toLowerCase()));
  return (
    <div className="section">
      <h2>LinkedIn network ({data.total_connections} connections)</h2>
      <div className="pill-note">
        Export your connections from LinkedIn: <strong>Me → Settings & Privacy → Data privacy → Get a copy of your data →
        "Connections" → Request archive</strong>. LinkedIn emails a link within about 10 minutes. Upload the
        <code> Connections.csv</code> from it here. Every company on this list is added to the daily job search, and
        the people become referral contacts. The app never logs into or scrapes LinkedIn.
      </div>
      <div className="toolbar">
        <label className="btn" style={{ cursor: "pointer", marginBottom: 0 }}>
          {busy ? "Importing..." : "Import Connections.csv"}
          <input type="file" accept=".csv" style={{ display: "none" }} onChange={onImport} disabled={busy} />
        </label>
        <div style={{ flex: 1 }} />
        <input type="text" placeholder="Search company..." value={search} onChange={(e) => setSearch(e.target.value)} />
      </div>
      <table>
        <thead>
          <tr><th>Company</th><th className="right">Connections</th><th className="right">Security people</th>
            <th className="right">Recruiters</th><th className="right">H-1B score</th><th>Job board</th></tr>
        </thead>
        <tbody>
          {rows.map((c) => (
            <React.Fragment key={c.company}>
              <tr onClick={() => setOpen(open === c.company ? null : c.company)} style={{ cursor: "pointer" }}>
                <td>{c.company}</td>
                <td className="right">{c.connections}</td>
                <td className="right">{c.security_people || "—"}</td>
                <td className="right">{c.recruiters || "—"}</td>
                <td className="right"><span className={"value " + scoreClass(c.sponsorship_score)}>{c.sponsorship_score || "—"}</span></td>
                <td className="muted">{c.job_board}</td>
              </tr>
              {open === c.company && c.contacts.map((p, i) => (
                <tr key={i} className="sub-row">
                  <td style={{ paddingLeft: 28 }}>{p.linkedin_url ? <a href={p.linkedin_url} target="_blank" rel="noreferrer">{p.name}</a> : p.name}</td>
                  <td colSpan="3" className="muted">{p.title}</td>
                  <td colSpan="2"><span className="badge saved">{p.kind}</span></td>
                </tr>
              ))}
            </React.Fragment>
          ))}
          {rows.length === 0 && <tr><td colSpan="6" className="empty">No connections imported yet.</td></tr>}
        </tbody>
      </table>
    </div>
  );
}

// --- Profile tab -------------------------------------------------------------
function Profile({ showToast }) {
  const [p, setP] = useState(null);
  const [families, setFamilies] = useState({});
  useEffect(() => {
    api("/api/profile").then((r) => { setP(r.profile); setFamilies(r.role_families); })
      .catch((e) => showToast("Error: " + e.message));
  }, []);
  if (!p) return null;

  const set = (k, v) => setP({ ...p, [k]: v });
  const setAnswer = (k, v) => setP({ ...p, answers: { ...p.answers, [k]: v } });
  const toggleRole = (k) => set("target_roles",
    p.target_roles.includes(k) ? p.target_roles.filter((x) => x !== k) : [...p.target_roles, k]);

  async function save() {
    try {
      const r = await api("/api/profile", { method: "PUT", body: JSON.stringify(p) });
      setP(r.profile);
      showToast("Profile saved");
    } catch (e) { showToast("Error: " + e.message); }
  }

  const text = (k, label, full) => (
    <div className={full ? "full" : ""} key={k}>
      <label>{label}</label>
      <input type="text" style={{ width: "100%" }} value={p[k] ?? ""} onChange={(e) => set(k, e.target.value)} />
    </div>
  );

  return (
    <div>
      <div className="section">
        <h2>What to search for</h2>
        <label>Role families</label>
        <div className="toolbar">
          {Object.entries(families).map(([k, label]) => (
            <button key={k} className={"tab " + (p.target_roles.includes(k) ? "active" : "")} onClick={() => toggleRole(k)}>{label}</button>
          ))}
        </div>
        <div className="form-grid">
          <div><label>Max years of experience a JD may ask for</label>
            <input type="number" min="0" max="15" value={p.max_years_experience} onChange={(e) => set("max_years_experience", Number(e.target.value))} /></div>
          <div><label>Jobs per day</label>
            <input type="number" min="5" max="150" value={p.daily_count} onChange={(e) => set("daily_count", Number(e.target.value))} /></div>
          <div><label>Max jobs per company per day</label>
            <input type="number" min="1" max="10" value={p.max_per_company} onChange={(e) => set("max_per_company", Number(e.target.value))} /></div>
          <div><label>Consider jobs found in the last N days</label>
            <input type="number" min="1" max="60" value={p.candidate_days} onChange={(e) => set("candidate_days", Number(e.target.value))} /></div>
          {[["us_only", "US locations only"], ["remote_ok", "Include remote jobs"],
            ["exclude_no_sponsorship", "Skip jobs that say no visa sponsorship / citizens only"],
            ["exclude_clearance", "Skip jobs that need a security clearance"]].map(([k, label]) => (
            <label key={k} style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <input type="checkbox" checked={!!p[k]} onChange={(e) => set(k, e.target.checked)} /> {label}
            </label>
          ))}
          <div className="full"><label>Companies to never show (comma-separated)</label>
            <input type="text" style={{ width: "100%" }} value={(p.exclude_companies || []).join(", ")}
              onChange={(e) => set("exclude_companies", e.target.value.split(",").map((s) => s.trim()).filter(Boolean))} /></div>
        </div>
      </div>

      <div className="section">
        <h2>Your details (used for autofill and messages)</h2>
        <div className="form-grid">
          {text("first_name", "First name")}{text("last_name", "Last name")}
          {text("email", "Email")}{text("phone", "Phone")}
          {text("location", "Location (City, ST)")}{text("linkedin_url", "LinkedIn URL")}
          {text("github_url", "GitHub URL")}{text("website", "Website / portfolio")}
          {text("current_company", "Current / most recent company")}{text("current_title", "Current / most recent title")}
          {text("school", "School")}{text("degree", "Degree")}
          {text("background", "One-line background for outreach messages", true)}
          {text("authorized_to_work_us", "Authorized to work in the US? (form answer)")}
          {text("requires_sponsorship", "Will you require visa sponsorship? (form answer)")}
          {[["how_did_you_hear", "How did you hear about us?"], ["willing_to_relocate", "Willing to relocate?"],
            ["salary_expectation", "Salary expectation (blank = leave for you)"], ["earliest_start", "Earliest start date"]].map(([k, label]) => (
            <div key={k}><label>{label}</label>
              <input type="text" style={{ width: "100%" }} value={p.answers[k] ?? ""} onChange={(e) => setAnswer(k, e.target.value)} /></div>
          ))}
        </div>
      </div>

      <div className="section">
        <h2>Master resume</h2>
        <div className="pill-note">The only source of facts for tailoring. Claude may reorder and reword it for each job, but it never adds anything that isn't here.</div>
        <textarea rows="22" style={{ width: "100%", fontFamily: "monospace", fontSize: 12 }}
          value={p.resume_text} onChange={(e) => set("resume_text", e.target.value)} />
      </div>
      <div className="toolbar"><button className="btn" onClick={save}>Save profile</button></div>
    </div>
  );
}

// --- App shell --------------------------------------------------------------
function App() {
  const [tab, setTab] = useState("today");
  const [stats, setStats] = useState(null);
  const [toast, showToast] = useToast();

  const loadStats = useCallback(async () => {
    try { setStats(await api("/api/dashboard/stats")); }
    catch (e) { showToast("Cannot reach API: " + e.message); }
  }, []);
  useEffect(() => { loadStats(); }, [loadStats]);

  return (
    <div>
      <div className="topbar">
        <div className="brand">
          <span className="dot">◆</span>
          <h1>H-1B Cyber Job Copilot</h1>
        </div>
      </div>
      <div className="container">
        <div className="tabs">
          {["today", "dashboard", "applications", "jobs", "sponsors", "startups", "network", "resume", "outreach", "follow-ups", "profile", "data"].map((t) => (
            <button key={t} className={"tab " + (tab === t ? "active" : "")}
              onClick={() => setTab(t)}>
              {t.charAt(0).toUpperCase() + t.slice(1)}
            </button>
          ))}
        </div>

        {tab === "today" && <Today reload={loadStats} showToast={showToast} />}
        {tab === "network" && <Network showToast={showToast} />}
        {tab === "startups" && <Startups showToast={showToast} />}
        {tab === "profile" && <Profile showToast={showToast} />}
        {tab === "dashboard" && (
          <React.Fragment>
            <Cards stats={stats} />
            <Applications reload={loadStats} showToast={showToast} />
          </React.Fragment>
        )}
        {tab === "applications" && <Applications reload={loadStats} showToast={showToast} />}
        {tab === "jobs" && <Jobs reload={loadStats} showToast={showToast} />}
        {tab === "sponsors" && <Sponsors showToast={showToast} />}
        {tab === "resume" && <ResumeMatch showToast={showToast} />}
        {tab === "outreach" && <Outreach showToast={showToast} />}
        {tab === "follow-ups" && <FollowUps reload={loadStats} showToast={showToast} />}
        {tab === "data" && <DataTools reload={loadStats} showToast={showToast} />}
      </div>
      {toast}
    </div>
  );
}

ReactDOM.createRoot(document.getElementById("root")).render(<App />);
