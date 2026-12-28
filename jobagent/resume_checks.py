"""Checks on a tailored resume before you use it.

Errors (fix before sending):
  - a skill/tool from the skill lexicon that your master resume never mentions
  - a number (metric, year, count) that isn't in your master resume
  - a bullet whose words mostly don't appear in your master resume
    (tailoring rewords and reorders; it must not add new claims)
  - your email or phone missing from the top of the resume
Warnings:
  - longer or shorter than a one-page resume usually is
  - characters ATS parsers handle badly (emoji, arrows, decorative symbols)
Adapted from the resume checks in sebasriva94-cpu/job-search-template (MIT).
"""
from __future__ import annotations

import re

from .resume_match import SKILL_LEXICON, _canon, _keywords, _present

_NUMBER = re.compile(r"(?<![\w.])\d[\d,.]*\+?%?")
_ODD_CHARS = re.compile(r"[☀-➿\U0001F300-\U0001FAFF←-⇿■-◿]")
_MIN_WORDS, _MAX_WORDS = 350, 800


def _bullets(md: str) -> list[str]:
    return [ln.strip()[2:].strip() for ln in md.splitlines()
            if ln.strip().startswith(("- ", "* ", "• "))]


def check_resume(tailored: str, master: str, profile: dict) -> list[dict]:
    issues: list[dict] = []
    t, m = tailored or "", master or ""
    t_lc, m_lc = t.lower(), m.lower()

    new_skills = sorted({_canon(s) for s in SKILL_LEXICON
                         if _present(s, t_lc) and not _present(s, m_lc)})
    if new_skills:
        issues.append({"level": "error", "message":
                       "Skills not in your master resume: " + ", ".join(new_skills)})

    master_nums = {n.rstrip("+%").replace(",", "") for n in _NUMBER.findall(m)}
    # Contact numbers (phone, zip) are allowed; they come from the profile.
    contact = " ".join(t.splitlines()[:4])
    body = t.replace(contact, " ") if contact else t
    new_nums = sorted({n for n in _NUMBER.findall(body)
                       if n.rstrip("+%").replace(",", "") not in master_nums})
    if new_nums:
        issues.append({"level": "error", "message":
                       "Numbers not in your master resume: " + ", ".join(new_nums[:10])})

    master_words = _keywords(m)
    for b in _bullets(t):
        words = _keywords(b)
        if len(words) >= 5:
            share = len(words & master_words) / len(words)
            if share < 0.6:
                issues.append({"level": "error", "message":
                               f"Bullet may add claims (only {share:.0%} of its words "
                               f"are in your master resume): \"{b[:120]}\""})

    head = "\n".join(t.splitlines()[:5]).lower()
    email = (profile.get("email") or "").lower()
    if email and email not in head:
        issues.append({"level": "error", "message": "Your email isn't in the contact line"})
    phone = re.sub(r"\D", "", profile.get("phone") or "")[-10:]
    if phone and phone not in re.sub(r"\D", "", head):
        issues.append({"level": "error", "message": "Your phone isn't in the contact line"})

    words = len(re.findall(r"\w+", t))
    if words > _MAX_WORDS:
        issues.append({"level": "warn", "message":
                       f"{words} words: likely more than one page (aim for {_MIN_WORDS}-{_MAX_WORDS})"})
    elif words < _MIN_WORDS:
        issues.append({"level": "warn", "message":
                       f"Only {words} words: looks thin for a one-page resume"})
    odd = sorted(set(_ODD_CHARS.findall(t)))
    if odd:
        issues.append({"level": "warn", "message":
                       "Characters ATS parsers may garble: " + " ".join(odd)})
    return issues
