// Reads the job on the current page: title, company, location, description,
// plus what Jobright says about sponsorship / citizenship / clearance.
// Injected into every frame when you open the popup; returns plain data.
(() => {
  const t = e => (e ? (e.innerText || e.textContent || "").trim() : "");
  const q = s => document.querySelector(s);
  const meta = n => (q(`meta[property="${n}"], meta[name="${n}"]`) || {}).content || "";
  const htmlText = html => {
    const doc = new DOMParser().parseFromString(html || "", "text/html");
    doc.querySelectorAll("br,p,li,div,h1,h2,h3,h4").forEach(n => n.append("\n"));
    return (doc.body.textContent || "").replace(/\n{3,}/g, "\n\n").trim();
  };
  const host = location.hostname.replace(/^www\./, "");
  const d = { url: location.href, site: host, flags: {} };

  // 1. Standard job data (schema.org JobPosting): most job sites have it.
  for (const s of document.querySelectorAll('script[type="application/ld+json"]')) {
    try {
      const j = JSON.parse(s.textContent);
      for (const x of [].concat(j["@graph"] || j)) {
        if (!x || x["@type"] !== "JobPosting") continue;
        d.title = x.title;
        d.company = (x.hiringOrganization || {}).name;
        const a = [].concat(x.jobLocation || [])[0];
        if (a && a.address) d.location = [a.address.addressLocality, a.address.addressRegion].filter(Boolean).join(", ");
        if (x.jobLocationType === "TELECOMMUTE") d.location = (d.location ? d.location + " · " : "") + "Remote";
        d.description = htmlText(x.description);
      }
    } catch (_) { /* not JSON */ }
  }

  // 2. Site-specific readers.
  if (host.endsWith("jobright.ai")) {
    d.source = "jobright";
    try {
      const nd = JSON.parse(t(q("#__NEXT_DATA__")) || "{}");
      const ds = ((nd.props || {}).pageProps || {}).dataSource || {};
      const j = ds.jobResult || {}, c = ds.companyResult || {};
      d.title = d.title || j.jobTitle;
      d.company = d.company || c.companyName;
      d.location = d.location || j.jobLocation;
      if (!d.description && j.jobSummary) d.description = j.jobSummary;
      const yes = v => v === true || v === "True" || v === "true";
      d.flags = {
        citizen_only: yes(j.isCitizenOnly), clearance: yes(j.isClearanceRequired),
        h1b_sponsor: yes(j.isH1bSponsor), salary: j.salaryDesc || "", seniority: j.jobSeniority || "",
        work_model: j.workModel || "", posted: j.publishTimeDesc || "", applicants: j.applicantsCount || "",
      };
      if (j.jobId) d.url = `https://jobright.ai/jobs/info/${j.jobId}`;
    } catch (_) { /* page layout changed: fall through to generic reading */ }
  } else if (host.endsWith("linkedin.com")) {
    d.source = "linkedin";
    const id = new URLSearchParams(location.search).get("currentJobId") || (location.pathname.match(/jobs\/view\/(\d+)/) || [])[1];
    if (id) d.url = `https://www.linkedin.com/jobs/view/${id}/`;
    d.title = d.title || t(q(".job-details-jobs-unified-top-card__job-title, .jobs-unified-top-card__job-title, .top-card-layout__title"));
    d.company = d.company || t(q(".job-details-jobs-unified-top-card__company-name, .jobs-unified-top-card__company-name, .topcard__org-name-link"));
    d.location = d.location || t(q(".job-details-jobs-unified-top-card__primary-description-container .tvm__text, .topcard__flavor--bullet"));
    d.description = d.description || t(q("#job-details, .jobs-description__content, .jobs-box__html-content, .description__text"));
  } else if (/greenhouse\.io$/.test(host)) {
    d.source = "greenhouse";
    d.title = d.title || t(q(".job__title h1, .app-title, h1"));
    const slug = (location.pathname.match(/^\/(?:embed\/job_app\/?)?([^/]+)/) || [])[1];
    const forCo = new URLSearchParams(location.search).get("for");
    d.company = d.company || t(q(".company-name")).replace(/^at\s+/i, "") || cap(forCo || slug);
    d.location = d.location || t(q(".job__location, .location"));
    d.description = d.description || t(q(".job__description, #content"));
  } else if (host === "jobs.lever.co") {
    d.source = "lever";
    d.title = d.title || t(q(".posting-headline h2, h2"));
    d.company = d.company || cap(location.pathname.split("/")[1]);
    d.location = d.location || t(q(".posting-categories .location, .sort-by-time"));
    d.description = d.description || t(q(".section-wrapper.page-full-width, .posting-page .content"));
  } else if (host === "jobs.ashbyhq.com") {
    d.source = "ashby";
    d.title = d.title || t(q("h1"));
    d.company = d.company || (document.title.split(/\s+@\s+/)[1] || "").trim() || cap(location.pathname.split("/")[1]);
  } else if (/myworkdayjobs\.com$/.test(host)) {
    d.source = "workday";
    d.title = d.title || t(q('[data-automation-id="jobPostingHeader"]'));
    d.company = d.company || cap(host.split(".")[0]);
    d.location = d.location || t(q('[data-automation-id="locations"] dd, [data-automation-id="locations"]'));
    d.description = d.description || t(q('[data-automation-id="jobPostingDescription"]'));
  }

  // 3. Anything else: the page's main heading and title.
  d.title = d.title || t(q("h1"));
  d.company = d.company || (document.title.match(/\b(?:at|@)\s+([^|–—-]+?)\s*(?:[|–—-].*)?$/) || [])[1] || meta("og:site_name");
  const sel = String(getSelection()).trim();
  if (sel.length >= 200) d.description = sel;
  if (!d.description) d.description = t(q("main") || document.body).slice(0, 20000);
  d.description = (d.description || "").slice(0, 30000);
  d.title = (d.title || "").replace(/\s+/g, " ").trim().slice(0, 200);
  d.company = (d.company || "").replace(/\s+/g, " ").trim().slice(0, 120);

  // How sure we are this is a job page (used to pick the best frame).
  d.confidence = (d.title ? 1 : 0) + (d.company ? 1 : 0) + (d.description.length > 400 ? 1 : 0)
    + (d.source ? 1 : 0) + (document.querySelector('script[type="application/ld+json"]') ? 1 : 0);
  d.hasForm = document.querySelectorAll('input:not([type="hidden"]), textarea, select').length >= 4;
  return d;

  function cap(s) {
    return (s || "").replace(/[-_]+/g, " ").replace(/\b\w/g, c => c.toUpperCase()).trim();
  }
})();
