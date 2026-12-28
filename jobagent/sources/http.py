"""HTTP with polite pauses, plus per-source health for the dashboard.

A host that answers 429 is paused (Retry-After, else 1 hour); a 403 pauses
only that board (6 hours). Pauses survive restarts (data/source-state.json).
"""
from __future__ import annotations

import html
import json
import os
import re
import threading
import time
from datetime import datetime
from urllib.parse import urlparse

import requests

from ..config import DATA

_PATH = os.path.join(DATA, "source-state.json")
_LOCK = threading.Lock()
_STATE: dict | None = None
UA = {"User-Agent": "Mozilla/5.0 (compatible; JobAgent/2.0; personal job search)"}


class CoolingDown(Exception):
    """The host is paused; nothing was sent."""


def _state() -> dict:
    global _STATE
    if _STATE is None:
        try:
            with open(_PATH, encoding="utf-8") as fh:
                _STATE = json.load(fh)
        except (OSError, ValueError):
            _STATE = {}
        _STATE.setdefault("cooldowns", {})
        _STATE.setdefault("sources", {})
    return _STATE


def save() -> None:
    with _LOCK:
        with open(_PATH, "w", encoding="utf-8") as fh:
            json.dump(_state(), fh, indent=1)


def paused(key: str) -> bool:
    with _LOCK:
        c = _state()["cooldowns"].get(key)
        return bool(c and c["until"] > time.time())


def pause(key: str, seconds: float, reason: str) -> None:
    with _LOCK:
        _state()["cooldowns"][key] = {"until": time.time() + seconds, "reason": reason}


def record(source: str, *, jobs: int, errors: list[str], note: str = "") -> None:
    status = "ok" if not errors else ("degraded" if jobs else "failed")
    with _LOCK:
        _state()["sources"][source] = {
            "status": status, "jobs": jobs, "note": note, "errors": errors[:5],
            "error_count": len(errors), "at": datetime.now().isoformat(timespec="seconds")}


def health() -> dict:
    now = time.time()
    with _LOCK:
        st = _state()
        return {"sources": dict(st["sources"]),
                "paused": {k: {"reason": v["reason"], "minutes_left": round((v["until"] - now) / 60)}
                           for k, v in st["cooldowns"].items() if v["until"] > now}}


def get(url: str, *, key: str | None = None, method: str = "GET", timeout: float = 25,
        **kw) -> requests.Response:
    host = urlparse(url).hostname or url
    key = key or host
    if paused(host) or paused(key):
        raise CoolingDown(key)
    r = requests.request(method, url, headers={**UA, **kw.pop("headers", {})},
                         timeout=timeout, **kw)
    retry = r.headers.get("Retry-After", "")
    if r.status_code == 429:
        pause(host, float(retry) if retry.isdigit() else 3600, "HTTP 429 (rate limited)")
    elif r.status_code == 403:
        pause(key, 6 * 3600, "HTTP 403")
    return r


def html_to_text(raw: str | None) -> str | None:
    if not raw:
        return None
    t = html.unescape(html.unescape(raw))
    t = re.sub(r"(?i)<\s*(br|/p|/li|/h\d|/div)\s*/?>", "\n", t)
    t = re.sub(r"(?i)<\s*li[^>]*>", "- ", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"[ \t\xa0]+", " ", t)
    return re.sub(r"\n\s*\n+", "\n\n", t).strip() or None


def request(method: str, url: str, **kw) -> requests.Response:
    return get(url, method=method, **kw)
