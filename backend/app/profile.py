"""The user's job-search profile: preferences, contact details, master resume.

Stored as a local JSON file (data/profile.json, git-ignored) rather than in the
code or the database so personal details never end up in the repository.
Everything else (daily curation, autofill, outreach drafts) reads from here.
"""
from __future__ import annotations

import json
import os
from typing import Any

from .config import get_settings

settings = get_settings()

# Role families the daily search can target -> cyber_taxonomy categories.
ROLE_FAMILIES: dict[str, dict[str, Any]] = {
    "grc": {
        "label": "GRC / Risk & Compliance",
        "categories": ["GRC & Audit"],
        "search_terms": ["GRC Analyst", "Cybersecurity Compliance Analyst",
                         "IT Risk Analyst"],
    },
    "soc": {
        "label": "SOC / Security Analyst",
        "categories": ["SOC & Blue Team", "Feeder & Bridge"],
        "search_terms": ["SOC Analyst", "Cybersecurity Analyst",
                         "Information Security Analyst"],
    },
    "ir_dfir": {
        "label": "Incident Response / DFIR",
        "categories": ["Threat Intel, Forensics & DFIR"],
        "search_terms": ["Incident Response Analyst", "Digital Forensics Analyst",
                         "Threat Hunter"],
    },
    "sec_eng": {
        "label": "Security / Cloud Security Engineering",
        "categories": ["Security Engineering & AppDev",
                       "Infra, Cloud & Network Security", "IAM"],
        "search_terms": ["Security Engineer", "Cloud Security Engineer",
                         "Detection Engineer"],
    },
    "pentest_appsec": {
        "label": "Pentest / AppSec",
        "categories": ["Vulnerability & Offensive"],
        "search_terms": ["Penetration Tester", "Application Security Engineer",
                         "Vulnerability Management Analyst"],
    },
}

DEFAULT_PROFILE: dict[str, Any] = {
    # Contact details (used by autofill and outreach drafts).
    "first_name": "",
    "last_name": "",
    "email": "",
    "phone": "",
    "location": "",
    "linkedin_url": "",
    "github_url": "",
    "website": "",
    "current_company": "",
    "current_title": "",
    "school": "",
    "degree": "",
    "graduation": "",
    "background": "",  # one-liner for outreach, e.g. "M.Eng. Cybersecurity at UMD"
    # Work authorization answers (used verbatim by autofill).
    "authorized_to_work_us": "Yes",
    "requires_sponsorship": "Yes",
    # Search preferences.
    "target_roles": list(ROLE_FAMILIES.keys()),
    "max_years_experience": 3,
    "us_only": True,
    "remote_ok": True,
    "exclude_companies": [],
    "exclude_no_sponsorship": True,
    "exclude_clearance": True,
    "daily_count": 50,
    "max_per_company": 3,
    "candidate_days": 21,
    # Master resume (plain text). Tailored versions are derived from this.
    "resume_text": "",
    # Stock answers for common application questions.
    "answers": {
        "how_did_you_hear": "Company website",
        "willing_to_relocate": "Yes",
        "eeo_decline": "I don't wish to answer",
        "salary_expectation": "",
        "earliest_start": "",
    },
}


def _path() -> str:
    return os.path.join(settings.data_dir, "profile.json")


def load_profile() -> dict[str, Any]:
    """Return the saved profile merged over defaults (new keys get defaults)."""
    profile = json.loads(json.dumps(DEFAULT_PROFILE))
    path = _path()
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            saved = json.load(fh)
        for k, v in saved.items():
            if k == "answers" and isinstance(v, dict):
                profile["answers"].update(v)
            else:
                profile[k] = v
    return profile


def save_profile(updates: dict[str, Any]) -> dict[str, Any]:
    profile = load_profile()
    for k, v in updates.items():
        if k not in DEFAULT_PROFILE:
            continue
        if k == "answers" and isinstance(v, dict):
            profile["answers"].update(v)
        else:
            profile[k] = v
    os.makedirs(settings.data_dir, exist_ok=True)
    with open(_path(), "w", encoding="utf-8") as fh:
        json.dump(profile, fh, indent=2, ensure_ascii=False)
    return profile


def target_categories(profile: dict[str, Any]) -> set[str]:
    cats: set[str] = set()
    for key in profile.get("target_roles") or []:
        fam = ROLE_FAMILIES.get(key)
        if fam:
            cats.update(fam["categories"])
    return cats


def full_name(profile: dict[str, Any]) -> str:
    return f"{profile.get('first_name', '')} {profile.get('last_name', '')}".strip()
