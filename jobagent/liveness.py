"""Is a posting still open? Uses each job board's own API where possible.

live / dead / unknown. Jobright links (sign-in walls) are always unknown.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor

from .db import Job
from .sources import http

_DEAD = re.compile(
    r"no longer accepting applications|job (?:is )?no longer available|position has been filled|"
    r"this job (?:has )?expired|posting (?:has been )?closed|job you are looking for (?:is no longer"
    r"|was not found|cannot be found)|no longer open|this position is closed|job not found|"
    r"the page you are looking for doesn'?t exist", re.I)


def _code(url: str, **kw) -> int | None:
    try:
        return http.get(url, timeout=20, **kw).status_code
    except Exception:  # noqa: BLE001
        return None


def _api(code: int | None) -> str:
    return "live" if code == 200 else "dead" if code in (404, 410) else "unknown"


def check_url(url: str | None, ashby: dict[str, set[str]] | None = None) -> str:
    if not url or "jobright.ai" in url:
        return "unknown"
    m = re.match(r"https?://(?:boards|job-boards)\.greenhouse\.io/([^/]+)/jobs/(\d+)", url)
    if m:
        return _api(_code(f"https://boards-api.greenhouse.io/v1/boards/{m[1]}/jobs/{m[2]}"))
    m = re.match(r"https?://jobs\.lever\.co/([^/]+)/([0-9a-f-]{36})", url)
    if m:
        return _api(_code(f"https://api.lever.co/v0/postings/{m[1]}/{m[2]}"))
    m = re.match(r"https?://jobs\.smartrecruiters\.com/([^/]+)/(\d+)", url)
    if m:
        return _api(_code(f"https://api.smartrecruiters.com/v1/companies/{m[1]}/postings/{m[2]}"))
    m = re.match(r"https?://([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?"
                 r"([^/]+)(/job/.+)", url)
    if m:
        t, wd, site, path = m.groups()
        return _api(_code(f"https://{t}.{wd}.myworkdayjobs.com/wday/cxs/{t}/{site}{path}",
                          headers={"Accept": "application/json"}))
    m = re.match(r"https?://jobs\.ashbyhq\.com/([^/]+)/([0-9a-f-]{36})", url)
    if m and ashby is not None:
        slug, jid = m.groups()
        if slug not in ashby:
            try:
                r = http.get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}", timeout=20)
                ashby[slug] = ({j.get("id") for j in r.json().get("jobs", [])}
                               if r.status_code == 200 else set())
            except Exception:  # noqa: BLE001
                return "unknown"
        return ("live" if jid in ashby[slug] else "dead") if ashby[slug] else "unknown"
    try:
        r = http.get(url, timeout=20, allow_redirects=True)
    except Exception:  # noqa: BLE001
        return "unknown"
    if r.status_code in (404, 410):
        return "dead"
    if r.status_code != 200:
        return "unknown"
    return "dead" if _DEAD.search(r.text[:200000]) else "live"


def check(jobs: list[Job]) -> dict[str, int]:
    ashby: dict[str, set[str]] = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        verdicts = list(pool.map(lambda j: check_url(j.url, ashby), jobs))
    out = {"live": 0, "dead": 0, "unknown": 0}
    for job, v in zip(jobs, verdicts):
        job.link_status = v
        out[v] += 1
    http.save()
    return out
