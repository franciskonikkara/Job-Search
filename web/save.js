(function () {
  var origin = "__ORIGIN__";
  var t = function (e) { return e ? (e.innerText || e.textContent || "").trim() : ""; };
  var q = function (s) { return document.querySelector(s); };
  var d = { url: location.href };
  var text = function (html) {
    var doc = new DOMParser().parseFromString(html || "", "text/html");
    doc.querySelectorAll("br,p,li,div,h1,h2,h3,h4").forEach(function (n) { n.append("\n"); });
    return (doc.body.textContent || "").replace(/\n{3,}/g, "\n\n").trim();
  };
  document.querySelectorAll('script[type="application/ld+json"]').forEach(function (s) {
    try {
      var j = JSON.parse(s.textContent);
      [].concat(j["@graph"] || j).forEach(function (x) {
        if (x && x["@type"] === "JobPosting") {
          d.title = x.title;
          d.company = (x.hiringOrganization || {}).name;
          var a = [].concat(x.jobLocation || [])[0];
          if (a && a.address) d.location = [a.address.addressLocality, a.address.addressRegion].filter(Boolean).join(", ");
          d.description = text(x.description);
        }
      });
    } catch (e) { /* not JSON */ }
  });
  if (/linkedin\.com$/.test(location.hostname)) {
    var id = new URLSearchParams(location.search).get("currentJobId") || (location.pathname.match(/jobs\/view\/(\d+)/) || [])[1];
    if (id) d.url = "https://www.linkedin.com/jobs/view/" + id + "/";
    d.title = d.title || t(q(".job-details-jobs-unified-top-card__job-title, .jobs-unified-top-card__job-title, .top-card-layout__title"));
    d.company = d.company || t(q(".job-details-jobs-unified-top-card__company-name, .jobs-unified-top-card__company-name, .topcard__org-name-link"));
    d.location = d.location || t(q(".job-details-jobs-unified-top-card__primary-description-container .tvm__text, .topcard__flavor--bullet"));
    d.description = d.description || t(q("#job-details, .jobs-description__content, .jobs-box__html-content, .description__text"));
  }
  d.title = d.title || t(q("h1"));
  var meta = function (n) { return (q('meta[property="' + n + '"], meta[name="' + n + '"]') || {}).content || ""; };
  d.company = d.company || (document.title.match(/\bat ([^|–—-]+?)\s*(?:[|–—-].*)?$/) || [])[1] || meta("og:site_name");
  var sel = String(getSelection()).trim();
  if (sel.length >= 200) d.description = sel;
  if (!d.description) d.description = t(q("main") || document.body).slice(0, 20000);
  window.open(origin + "/save.html#" + encodeURIComponent(JSON.stringify(d)), "_blank");
})();
