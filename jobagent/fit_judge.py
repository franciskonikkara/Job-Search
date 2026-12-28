"""Fit verdict for a job: Apply / Maybe / Skip, from Claude's labels plus code rules.

Claude (in the daily-jobs skill) labels five dimensions strong / partial / weak
and copies a phrase from the job posting as evidence for each. Claude never
decides the verdict; this module does:

  1. Every evidence phrase is checked against the posting text (exact after
     normalising, else a fuzzy match at 0.90 or better). A label whose evidence
     can't be found is capped at "partial".
  2. Weighted score: experience 35, skills 25, role 15, logistics 15, pay 10
     (strong = full, partial = half, weak = 0).
  3. Confidence: all five verified = supported, three or four = partial,
     fewer = unknown. Unknown never gets Apply.
  4. Label: Apply at 75+ with experience and skills not weak and no blocker;
     Skip under 45 or with a blocker (clearance, citizenship-only, no
     sponsorship, far too senior); otherwise Maybe. A prompt-injection notice
     caps it at Maybe.
Adapted from scripts/judge.py in sebasriva94-cpu/job-search-template (MIT).
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

WEIGHTS = {"experience": 35, "skills": 25, "role": 15, "logistics": 15, "pay": 10}
POINTS = {"strong": 1.0, "partial": 0.5, "weak": 0.0}
BLOCKERS = {"clearance", "citizenship", "no_sponsorship", "too_senior"}

_NORM = re.compile(r"[^a-z0-9+#]+")


def _norm(text: str) -> str:
    return " ".join(_NORM.sub(" ", (text or "").lower()).split())


def evidence_found(evidence: str, posting: str, threshold: float = 0.90) -> bool:
    e, p = _norm(evidence), _norm(posting)
    if not e or len(e) < 8:
        return False
    if e in p:
        return True
    ew, pw = e.split(), p.split()
    n = len(ew)
    if n > len(pw):
        return False
    for i in range(0, len(pw) - n + 1):
        if SequenceMatcher(None, e, " ".join(pw[i:i + n])).ratio() >= threshold:
            return True
    return False


def score_fit(fit: dict | None, posting: str, injection: bool = False) -> dict:
    """Turn Claude's labels into a verdict. Returns a JSON-able dict."""
    if not fit or not (posting or "").strip():
        return {"label": "Unscored", "score": None, "dims": {}, "blockers": [],
                "confidence": "unknown", "summary": (fit or {}).get("summary")}
    dims, verified, total = {}, 0, 0.0
    for dim, weight in WEIGHTS.items():
        d = (fit.get("dimensions") or {}).get(dim) or {}
        label = d.get("label") if d.get("label") in POINTS else "weak"
        ok = evidence_found(d.get("evidence") or "", posting)
        verified += ok
        if not ok and label == "strong":
            label = "partial"
        total += weight * POINTS[label]
        dims[dim] = {"label": label, "claimed": d.get("label"),
                     "evidence": d.get("evidence"), "verified": ok,
                     "note": d.get("note")}
    score = round(total)
    blockers = sorted(set(fit.get("blockers") or []) & BLOCKERS)
    confidence = "supported" if verified == 5 else "partial" if verified >= 3 else "unknown"
    if blockers or score < 45:
        label = "Skip"
    elif (score >= 75 and dims["experience"]["label"] != "weak"
          and dims["skills"]["label"] != "weak" and confidence != "unknown"
          and not injection):
        label = "Apply"
    else:
        label = "Maybe"
    return {"label": label, "score": score, "dims": dims, "blockers": blockers,
            "confidence": confidence, "summary": fit.get("summary")}
