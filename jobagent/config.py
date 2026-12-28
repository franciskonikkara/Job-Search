"""Paths, settings (.env) and your profile (data/profile.json).

Everything personal lives in data/, which git ignores: the profile with your
master resume, the database, tailored resumes, logs and the autofill browser
profile. Optional API keys go in .env (see .env.example).
"""
from __future__ import annotations

import json
import os
from typing import Any

from dotenv import load_dotenv

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
DAILY = os.path.join(DATA, "daily")
os.makedirs(DAILY, exist_ok=True)
load_dotenv(os.path.join(ROOT, ".env"))


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


DB_PATH = os.path.join(DATA, "jobagent.db")
EXCEL_PATH = os.path.join(DATA, "job-log.xlsx")

# Role families -> roles.py categories.
ROLE_FAMILIES: dict[str, dict[str, Any]] = {
    "grc": {"label": "GRC / Risk & Compliance", "categories": ["GRC & Audit"]},
    "soc": {"label": "SOC / Security Analyst",
            "categories": ["SOC & Blue Team", "Feeder & Bridge"]},
    "ir_dfir": {"label": "Incident Response / DFIR",
                "categories": ["Threat Intel, Forensics & DFIR"]},
    "sec_eng": {"label": "Security / Cloud / Network Security Engineering",
                "categories": ["Security Engineering & AppDev",
                               "Infra, Cloud & Network Security", "IAM"]},
    "pentest_appsec": {"label": "Pentest / AppSec",
                       "categories": ["Vulnerability & Offensive"]},
    "consulting": {"label": "Cybersecurity Consulting / Advisory",
                   "categories": ["Consulting & Advisory"]},
    "devops": {"label": "DevOps / SRE / Cloud Engineering",
               "categories": ["DevOps & Cloud Engineering"]},
    "python": {"label": "Python Engineering", "categories": ["Python Engineering"]},
}

DEFAULT_PROFILE: dict[str, Any] = {
    "first_name": "", "last_name": "", "email": "", "phone": "", "location": "",
    "linkedin_url": "", "github_url": "", "website": "",
    "current_company": "", "current_title": "", "school": "", "degree": "",
    "graduation": "", "background": "",
    "authorized_to_work_us": "Yes", "requires_sponsorship": "Yes",
    "target_roles": list(ROLE_FAMILIES),
    "max_years_experience": 3,
    "us_only": True, "remote_ok": True,
    "exclude_companies": [],
    "exclude_no_sponsorship": True, "exclude_clearance": True,
    # Defense / military / intelligence contractors and jobs for federal agencies.
    "exclude_defense": True,
    # The daily list: how many jobs, and what share comes from startups and
    # unicorns (YC, VC-backed, $1B+ private companies).
    "daily_count": 50,
    "startup_share": 0.20,
    "max_per_company": 3,
    "candidate_days": 21,
    # Contacts to find per company, and when to remind you to follow up.
    "contacts_per_company": 3,
    "follow_up_days": 10,
    "autofill_browser": "chrome",
    "resume_text": "",
    "answers": {
        "how_did_you_hear": "Company website", "willing_to_relocate": "Yes",
        "eeo_decline": "I don't wish to answer", "salary_expectation": "",
        "earliest_start": "",
    },
}

_PROFILE = os.path.join(DATA, "profile.json")


def load_profile() -> dict[str, Any]:
    data: dict[str, Any] = {}
    if os.path.exists(_PROFILE):
        with open(_PROFILE, encoding="utf-8") as fh:
            data = json.load(fh)
    merged = {**DEFAULT_PROFILE, **data}
    merged["answers"] = {**DEFAULT_PROFILE["answers"], **(data.get("answers") or {})}
    return merged


def save_profile(updates: dict[str, Any]) -> dict[str, Any]:
    current = load_profile()
    for k, v in updates.items():
        if k in DEFAULT_PROFILE:
            current[k] = v
    with open(_PROFILE, "w", encoding="utf-8") as fh:
        json.dump(current, fh, indent=2, ensure_ascii=False)
    return current


def full_name(p: dict[str, Any]) -> str:
    return f"{p.get('first_name', '')} {p.get('last_name', '')}".strip()


def target_categories(p: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for key in p.get("target_roles") or []:
        out.update(ROLE_FAMILIES.get(key, {}).get("categories", []))
    return out
