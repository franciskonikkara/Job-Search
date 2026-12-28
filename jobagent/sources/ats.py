"""Live job fetching from public ATS (applicant tracking system) APIs.

These are official, publicly documented JSON endpoints that companies expose
to power their own job boards. They return ONLY currently-open postings, so
nothing is stale, and each posting has a real apply URL. No scraping, no
Google, no ToS violation.

Supported platforms:
  - Greenhouse: https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true
  - Lever:      https://api.lever.co/v0/postings/{slug}?mode=json
  - Ashby:      https://api.ashbyhq.com/posting-api/job-board/{slug}
  - Workday:    https://{tenant}.wdN.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs
  - SmartRecruiters: https://api.smartrecruiters.com/v1/companies/{id}/postings
Workday and SmartRecruiters boards are learned from posting URLs already seen
(board_from_url), since their addresses can't be guessed from a name.
Requests go through source_health, which pauses a host that answers 429/403.

Each company must be identified by (platform, slug). Not every company is on
every platform, so a wrong slug simply yields 0 jobs (handled gracefully).
"""
from __future__ import annotations

import html
import re
import time
from dataclasses import dataclass, field

import requests

from . import http as sh


_TIMEOUT = 25


@dataclass
class ATSJob:
    company: str
    title: str
    location: str | None
    url: str | None
    remote: bool
    platform: str
    posted: str | None = None
    description: str | None = None


@dataclass
class ATSFetchResult:
    jobs: list[ATSJob] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def html_to_text(raw: str | None) -> str | None:
    """Plain text from (possibly entity-escaped) posting HTML."""
    if not raw:
        return None
    t = html.unescape(html.unescape(raw))
    t = re.sub(r"(?i)<\s*(br|/p|/li|/h\d|/div)\s*/?>", "\n", t)
    t = re.sub(r"(?i)<\s*li[^>]*>", "- ", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"[ \t\xa0]+", " ", t)
    t = re.sub(r"\n\s*\n+", "\n\n", t)
    return t.strip() or None


def _is_remote(text: str | None) -> bool:
    t = (text or "").lower()
    return "remote" in t or "anywhere" in t or "distributed" in t


def fetch_greenhouse(slug: str, company: str | None = None) -> ATSFetchResult:
    res = ATSFetchResult()
    url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
    try:
        r = sh.request("GET", url, key=f"greenhouse:{slug}", timeout=_TIMEOUT)
        if r.status_code != 200:
            res.errors.append(f"greenhouse:{slug} HTTP {r.status_code}")
            return res
        data = r.json()
        for j in data.get("jobs", []):
            loc = (j.get("location") or {}).get("name")
            res.jobs.append(ATSJob(
                company=company or slug,
                title=j.get("title", "").strip(),
                location=loc,
                url=j.get("absolute_url"),
                remote=_is_remote(loc),
                platform="greenhouse",
                posted=j.get("first_published") or j.get("updated_at"),
                description=html_to_text(j.get("content")),
            ))
    except (requests.RequestException, sh.CoolingDown) as exc:
        res.errors.append(f"greenhouse:{slug} {exc}")
    return res


def fetch_lever(slug: str, company: str | None = None) -> ATSFetchResult:
    res = ATSFetchResult()
    url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
    try:
        r = sh.request("GET", url, key=f"lever:{slug}", timeout=_TIMEOUT)
        if r.status_code != 200:
            res.errors.append(f"lever:{slug} HTTP {r.status_code}")
            return res
        for j in r.json():
            cats = j.get("categories", {}) or {}
            loc = cats.get("location")
            wt = (cats.get("commitment") or "") + " " + (
                j.get("workplaceType") or ""
            )
            res.jobs.append(ATSJob(
                company=company or slug,
                title=(j.get("text") or "").strip(),
                location=loc,
                url=j.get("hostedUrl"),
                remote=_is_remote(loc) or _is_remote(wt)
                or (j.get("workplaceType") == "remote"),
                platform="lever",
                posted=str(j.get("createdAt")) if j.get("createdAt") else None,
                description=_lever_description(j),
            ))
    except (requests.RequestException, sh.CoolingDown) as exc:
        res.errors.append(f"lever:{slug} {exc}")
    return res


def _lever_description(j: dict) -> str | None:
    parts = [j.get("descriptionPlain") or ""]
    for block in j.get("lists") or []:
        parts.append(block.get("text") or "")
        parts.append(html_to_text(block.get("content")) or "")
    parts.append(j.get("additionalPlain") or "")
    text = "\n".join(p for p in parts if p).strip()
    return text or None


def fetch_ashby(slug: str, company: str | None = None) -> ATSFetchResult:
    res = ATSFetchResult()
    url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
    try:
        r = sh.request("GET", url, key=f"ashby:{slug}", timeout=_TIMEOUT)
        if r.status_code != 200:
            res.errors.append(f"ashby:{slug} HTTP {r.status_code}")
            return res
        data = r.json()
        for j in data.get("jobs", []):
            loc = j.get("location")
            res.jobs.append(ATSJob(
                company=company or slug,
                title=(j.get("title") or "").strip(),
                location=loc,
                url=j.get("jobUrl") or j.get("applyUrl"),
                remote=bool(j.get("isRemote")) or _is_remote(loc),
                platform="ashby",
                posted=j.get("publishedDate"),
                description=j.get("descriptionPlain")
                or html_to_text(j.get("descriptionHtml")),
            ))
    except (requests.RequestException, sh.CoolingDown) as exc:
        res.errors.append(f"ashby:{slug} {exc}")
    return res


# Board searches for Workday / SmartRecruiters, which have no "list everything"
# endpoint worth pulling for big employers. Titles are filtered with is_cyber
# before any per-job detail request.
_SEARCH_TERMS = ["security", "cyber", "GRC", "incident response"]
_WORKDAY_PAGE = 20
_WORKDAY_PAGES = 2
# Workday sites answer 429 after a quick burst; space requests to one site out.
_WORKDAY_PAUSE = 1.5


def _workday_posted(text: str | None) -> str | None:
    """'Posted 6 Days Ago' / 'Posted Today' -> ISO date."""
    from datetime import date, timedelta
    t = (text or "").lower()
    if "today" in t:
        return date.today().isoformat()
    if "yesterday" in t:
        return (date.today() - timedelta(days=1)).isoformat()
    m = re.search(r"(\d+)\+?\s*days?", t)
    return (date.today() - timedelta(days=int(m.group(1)))).isoformat() if m else None


def fetch_workday(slug: str, company: str | None = None) -> ATSFetchResult:
    """slug = "<tenant>.wdN.myworkdayjobs.com|<site>" (learned from job links).

    Uses the JSON endpoints behind every public Workday career site.
    """
    from ..roles import is_target

    res = ATSFetchResult()
    host, _, site = slug.partition("|")
    tenant = host.split(".")[0]
    base = f"https://{host}/wday/cxs/{tenant}/{site}"
    key = f"workday:{host}"
    seen: dict[str, dict] = {}
    try:
        for term in _SEARCH_TERMS:
            for page in range(_WORKDAY_PAGES):
                time.sleep(_WORKDAY_PAUSE)
                r = sh.request("POST", base + "/jobs", key=key, timeout=_TIMEOUT,
                               headers={"Accept": "application/json"},
                               json={"appliedFacets": {}, "limit": _WORKDAY_PAGE,
                                     "offset": page * _WORKDAY_PAGE, "searchText": term})
                if r.status_code != 200:
                    res.errors.append(f"workday:{host} HTTP {r.status_code}")
                    if r.status_code == 429:
                        return res
                    break
                data = r.json()
                for p in data.get("jobPostings") or []:
                    if p.get("externalPath"):
                        seen.setdefault(p["externalPath"], p)
                if (page + 1) * _WORKDAY_PAGE >= int(data.get("total") or 0):
                    break
        for path, p in seen.items():
            title = (p.get("title") or "").strip()
            if not is_target(title):
                continue
            desc, posted = None, _workday_posted(p.get("postedOn"))
            time.sleep(_WORKDAY_PAUSE)
            d = sh.request("GET", base + path, key=key, timeout=_TIMEOUT,
                           headers={"Accept": "application/json"})
            if d.status_code == 200:
                info = d.json().get("jobPostingInfo") or {}
                desc = html_to_text(info.get("jobDescription"))
                posted = info.get("startDate") or posted
            loc = p.get("locationsText")
            res.jobs.append(ATSJob(
                company=company or tenant, title=title, location=loc,
                url=f"https://{host}/{site}{path}", remote=_is_remote(loc),
                platform="workday", posted=posted, description=desc,
            ))
    except (requests.RequestException, ValueError, sh.CoolingDown) as exc:
        res.errors.append(f"workday:{host} {exc}")
    return res


def fetch_smartrecruiters(slug: str, company: str | None = None) -> ATSFetchResult:
    """slug = SmartRecruiters company identifier (from jobs.smartrecruiters.com/<id>/...)."""
    from ..roles import is_target

    res = ATSFetchResult()
    base = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings"
    key = f"smartrecruiters:{slug}"
    seen: dict[str, dict] = {}
    try:
        for term in _SEARCH_TERMS:
            r = sh.request("GET", base, key=key, timeout=_TIMEOUT,
                           params={"q": term, "limit": 100})
            if r.status_code != 200:
                res.errors.append(f"smartrecruiters:{slug} HTTP {r.status_code}")
                break
            for p in r.json().get("content") or []:
                seen.setdefault(str(p.get("id")), p)
        for pid, p in seen.items():
            title = (p.get("name") or "").strip()
            if not is_target(title):
                continue
            d = sh.request("GET", f"{base}/{pid}", key=key, timeout=_TIMEOUT)
            detail = d.json() if d.status_code == 200 else {}
            sections = (detail.get("jobAd") or {}).get("sections") or {}
            desc = "\n\n".join(
                html_to_text(sections.get(k, {}).get("text")) or ""
                for k in ("jobDescription", "qualifications", "additionalInformation")
            ).strip() or None
            loc = (p.get("location") or {})
            loc_text = loc.get("fullLocation") or ", ".join(
                x for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x)
            res.jobs.append(ATSJob(
                company=company or slug, title=title, location=loc_text or None,
                url=detail.get("postingUrl") or f"https://jobs.smartrecruiters.com/{slug}/{pid}",
                remote=bool(loc.get("remote")) or _is_remote(loc_text),
                platform="smartrecruiters", posted=p.get("releasedDate"),
                description=desc,
            ))
    except (requests.RequestException, ValueError, sh.CoolingDown) as exc:
        res.errors.append(f"smartrecruiters:{slug} {exc}")
    return res


_FETCHERS = {
    "greenhouse": fetch_greenhouse,
    "lever": fetch_lever,
    "ashby": fetch_ashby,
    "workday": fetch_workday,
    "smartrecruiters": fetch_smartrecruiters,
}


def board_from_url(url: str | None) -> tuple[str, str] | None:
    """(platform, slug) of the job board a posting URL lives on, if readable."""
    if not url:
        return None
    m = re.match(r"https?://([a-z0-9-]+\.wd\d+\.myworkdayjobs\.com)/"
                 r"(?:[a-z]{2}-[A-Z]{2}/)?([^/?#]+)/", url)
    if m and m.group(2) != "job":
        return "workday", f"{m.group(1)}|{m.group(2)}"
    m = re.match(r"https?://jobs\.smartrecruiters\.com/([^/?#]+)/", url)
    if m:
        return "smartrecruiters", m.group(1)
    m = re.match(r"https?://(?:boards|job-boards)\.greenhouse\.io/([^/?#]+)/", url)
    if m and m.group(1) != "embed":
        return "greenhouse", m.group(1)
    m = re.match(r"https?://jobs\.lever\.co/([^/?#]+)/", url)
    if m:
        return "lever", m.group(1)
    m = re.match(r"https?://jobs\.ashbyhq\.com/([^/?#]+)/", url)
    if m:
        return "ashby", m.group(1)
    return None


def fetch_company(platform: str, slug: str, company: str | None = None) -> ATSFetchResult:
    fn = _FETCHERS.get(platform)
    if fn is None:
        r = ATSFetchResult()
        r.errors.append(f"unknown platform: {platform}")
        return r
    return fn(slug, company)
