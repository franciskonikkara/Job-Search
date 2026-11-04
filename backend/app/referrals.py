"""Find people to ask for a referral, and draft the first message.

People come from two places:
  - your LinkedIn connections at the company (from the Connections.csv import),
    ranked security team > hiring manager > recruiter > anyone else;
  - search links for the hiring team and recruiters that you open yourself.
    The app does not scrape LinkedIn; it builds Google queries scoped to
    linkedin.com/in that you click.

The template drafts here are a baseline. The daily Claude Code run replaces
them with messages written for the specific job and person.
"""
from __future__ import annotations

from urllib.parse import quote_plus

from . import models
from .company_match import CompanyIndex
from .outreach import OutreachInput, generate
from .profile import full_name

_SEARCH = "https://www.google.com/search?q="

_RANK = {
    models.ContactType.CYBERSECURITY_EMPLOYEE: 0,
    models.ContactType.HIRING_MANAGER: 1,
    models.ContactType.RECRUITER: 2,
    models.ContactType.ALUMNI: 3,
    models.ContactType.FORMER_COLLEAGUE: 3,
    models.ContactType.EMPLOYEE: 4,
    models.ContactType.OTHER: 5,
}


def short_company(name: str) -> str:
    """'Amazon Com Services Llc' -> 'Amazon Com Services' for messages/searches."""
    from .company_match import core_tokens
    toks = core_tokens(name)
    return " ".join(t.capitalize() for t in toks[:3]) or name


def contacts_for(network: CompanyIndex[models.Contact], company_name: str,
                 limit: int = 5) -> list[models.Contact]:
    hits = {c.id: c for c in network.lookup(company_name)}.values()
    return sorted(hits, key=lambda c: (_RANK.get(c.contact_type, 9), c.name))[:limit]


def search_links(company_name: str, job_title: str) -> list[dict[str, str]]:
    co = short_company(company_name)
    queries = [
        ("Hiring manager / security leads",
         f'site:linkedin.com/in "{co}" ("security" OR "cyber") '
         f'("manager" OR "director" OR "lead" OR "head")'),
        ("Recruiters for security roles",
         f'site:linkedin.com/in "{co}" ("technical recruiter" OR '
         f'"talent acquisition" OR "recruiter") ("security" OR "cyber" OR "technology")'),
        ("People on the team",
         f'site:linkedin.com/in "{co}" "{job_title}"'),
    ]
    return [{"label": label, "query": q, "url": _SEARCH + quote_plus(q)}
            for label, q in queries]


def template_drafts(profile: dict, job: models.Job, company_name: str,
                    contacts: list[models.Contact]) -> list[dict]:
    me = full_name(profile)
    bg = profile.get("background") or ""
    out = []
    for c in contacts:
        kind = ("linkedin_message" if c.contact_type == models.ContactType.RECRUITER
                else "referral_request")
        d = generate(OutreachInput(
            kind=kind, company=short_company(company_name), role=job.title,
            contact_name=c.name, your_name=me, your_background=bg,
        ))
        out.append({
            "name": c.name, "title": c.title, "linkedin_url": c.linkedin_url,
            "kind": c.contact_type.value, "subject": d.subject, "message": d.body,
        })
    if not contacts:
        d = generate(OutreachInput(
            kind="linkedin_connection", company=short_company(company_name),
            role=job.title, your_name=me, your_background=bg,
        ))
        out.append({
            "name": "", "title": "Recruiter or hiring manager (find via search links)",
            "linkedin_url": None, "kind": "Cold connection note",
            "subject": d.subject, "message": d.body,
        })
    return out
