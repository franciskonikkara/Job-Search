"""Cybersecurity role taxonomy and seniority detection.

Categorizes job titles into the 8 groups the user cares about and detects
entry-level seniority. Used by the job ingester (to filter/tag fetched jobs)
and by the bulletin query builder (to offer role presets).
"""
from __future__ import annotations

import re

# 8 categories -> representative title keywords/phrases (lowercase).
CATEGORIES: dict[str, list[str]] = {
    "SOC & Blue Team": [
        "soc analyst", "security operations center", "security operations",
        "cybersecurity analyst", "information security analyst",
        "security monitoring", "incident response analyst",
        "threat monitoring", "detection & response", "detection and response",
        "detection engineer", "security specialist", "it security specialist",
        "mssp", "managed security", "blue team", "siem", "cyber security analyst",
    ],
    "Vulnerability & Offensive": [
        "penetration tester", "pen tester", "pentester",
        "vulnerability assessment", "vulnerability management",
        "vulnerability analyst", "ethical hacker",
        "application security analyst", "appsec analyst",
        "security researcher", "red team", "purple team",
        "security assessment",
    ],
    # Plain "compliance analyst" / "audit" are left out on purpose: most such
    # roles are finance, healthcare or legal compliance, not security.
    "GRC & Audit": [
        "grc", "governance, risk", "governance risk", "it compliance",
        "it auditor", "it audit", "cyber risk", "security risk analyst",
        "information security risk", "security compliance",
        "third-party risk", "tprm", "it risk and compliance",
        "cybersecurity compliance", "cyber security compliance",
        "grc analyst", "grc engineer", "grc specialist", "it risk",
        "information assurance", "isso", "cyber compliance",
        "security governance", "fedramp", "technology risk",
    ],
    "IAM": [
        "iam analyst", "identity & access", "identity and access",
        "access control", "directory services", "identity security",
        "privileged access", "pam ", "iam engineer", "identity engineer",
    ],
    "Infra, Cloud & Network Security": [
        "cloud security", "network security", "firewall",
        "security infrastructure", "systems security", "infrastructure security",
        "cloud security engineer", "network security analyst", "network security engineer",
    ],
    "Security Engineering & AppDev": [
        "application security engineer", "product security",
        "cybersecurity engineer", "security software engineer",
        "security engineer", "devsecops", "appsec engineer", "cyber security engineer",
        "security automation", "soar engineer",
    ],
    "Consulting & Advisory": [
        "security consultant", "cybersecurity consultant", "cyber security consultant",
        "cyber consultant", "information security consultant", "security advisory",
        "cyber advisory", "cyber risk consultant",
    ],
    # Not security, but on your list: DevOps, SRE, platform and cloud engineering.
    "DevOps & Cloud Engineering": [
        "devops", "devops engineer", "site reliability", "sre", "platform engineer",
        "cloud engineer", "cloud infrastructure engineer", "infrastructure engineer",
        "cloud operations", "cloud ops", "kubernetes", "build and release", "release engineer",
        "cloud platform engineer", "devops engineer intern",
    ],
    # Not security, but on your list: Python engineering roles.
    "Python Engineering": [
        "python engineer", "python developer", "python software engineer",
        "python backend engineer", "python programmer", "python",
    ],
    "Threat Intel, Forensics & DFIR": [
        "threat intelligence", "cti analyst", "digital forensics",
        "dfir", "digital forensic", "computer forensic", "cyber forensic",
        "forensic analyst", "forensic examiner", "cybercrime", "threat hunter", "threat hunting",
        "incident response", "incident responder", "csirt", "cyber triage",
        "cyber defense",
    ],
    "Feeder & Bridge": [
        "security administrator", "security analyst", "noc analyst",
        "noc technician", "noc engineer", "network operations center",
        "security technician", "cybersecurity technician",
        "security support", "security rotational", "security associate",
        "systems administrator",
    ],
}

# Categories on your list that aren't security work.
NON_SECURITY_CATEGORIES = ("DevOps & Cloud Engineering", "Python Engineering")

# Broad "is this cyber at all" keywords (any category hit also qualifies).
# NOTE: these are matched as WHOLE WORDS/PHRASES (see _contains), so short
# tokens like "soc" or "iam" won't match inside "aSSOCiate" or "mIAMi".
CORE_KEYWORDS = [
    "cybersecurity", "cyber security", "information security", "infosec",
    "security analyst", "soc", "soc analyst", "vulnerability", "appsec",
    "application security", "iam", "identity and access", "grc",
    "penetration tester", "penetration testing", "threat intelligence",
    "threat hunting", "threat detection", "digital forensics",
    "incident response", "devsecops", "security engineer",
    "security operations", "malware", "siem", "red team", "blue team",
    "purple team", "cloud security", "network security",
    "security compliance", "security risk", "security administrator",
    "security specialist", "security consultant", "security architect",
    "security researcher", "security operations center", "ethical hacker",
    "pentester", "pen tester", "security governance",
]

# Titles that are general software/other engineering and must NOT be treated
# as cybersecurity even if a stray token matches. If a title contains one of
# these AND no strong cyber phrase, it is excluded.
NON_CYBER_MARKERS = [
    "software engineer", "software developer", "full stack", "fullstack",
    "front end", "frontend", "back end", "backend", "web developer",
    "mobile", "ios ", "android", "data engineer", "data scientist",
    "data analyst", "machine learning", "ml engineer", "ai engineer",
    "devops engineer", "platform engineer", "qa engineer",
    "quality assurance", "solutions engineer", "sales engineer",
    "embedded software", "embedded sw", "firmware", "game", "ui engineer",
    "ux ", "business analyst", "product manager", "project manager",
    "marketing", "designer", "accountant", "controller", "recruiter",
    "mechanical", "electrical engineer", "civil engineer", "biomedical",
]

# Never cyber, even with a strong phrase ("Counsel, National Security Compliance").
# Titles from other fields that borrow security words ("Forensic Toxicology
# Scientist", "Security Guard", "Asset Backed Securities Quant").
NEVER_CYBER = [
    "counsel", "attorney", "lawyer", "paralegal", "legal",
    "toxicology", "laboratory", "lab scientist", "clinical", "psychologist",
    "psychology", "counselling", "counseling", "pathology", "nurse", "chemist",
    "dna", "valuation", "litigation", "accounting", "securities", "guard",
    "concierge", "officer patrol", "loss prevention", "homeland",
    # Not jobs you can take with a master's: PhD-only research, teaching / coaching.
    "phd", "ph d", "postdoc", "postdoctoral", "coach", "instructor", "professor", "lecturer",
]

# Strong cyber phrases: if present, the title is cyber regardless of any
# non-cyber marker (e.g. "Security Software Engineer", "Product Security
# Engineer", "Application Security Engineer" are genuinely cyber).
STRONG_CYBER = [
    "cybersecurity", "cyber security", "information security", "infosec",
    "soc analyst", "security operations center", "security operations",
    "incident response", "threat intelligence", "threat hunting",
    "threat detection", "penetration test", "pentest", "pen tester",
    "ethical hacker", "vulnerability", "appsec", "application security",
    "product security", "security engineer", "devsecops", "malware",
    "digital forensics", "siem", "red team", "blue team",
    "purple team", "cloud security", "network security", "security analyst",
    "iam analyst", "identity and access", "privileged access",
    "security architect", "security researcher", "security specialist",
    "security administrator", "security compliance", "security risk",
    "grc analyst", "security consultant", "detection and response",
    "detection engineer", "security governance", "it auditor", "cyber risk",
    "security software engineer", "zero trust", "identity security",
    "access control", "security assessment", "security monitoring",
    "grc engineer", "grc specialist", "information assurance",
    "cyber compliance", "incident responder", "csirt", "cyber defense",
]

# Seniority modifiers that mark an entry-level / early-career role.
# Matched as whole words (punctuation stripped), so "i" matches "Analyst I".
ENTRY_MODIFIERS = [
    "junior", "jr", "associate", "entry", "entry level", "early career",
    "graduate", "grad", "new grad", "intern", "internship", "level 1",
    "level i", "tier 1", "tier i", "l1", "i", "trainee", "apprentice",
    "campus", "university",
]

# Senior markers used to exclude when entry-only is requested.
SENIOR_MARKERS = [
    "senior", "sr", "staff", "principal", "lead", "manager", "director",
    "vp", "vice president", "avp", "svp", "head", "architect", "ii", "iii", "iv", "level 2", "level 3",
    "level ii", "level iii", "distinguished", "expert", "chief", "mid",
]

_WORDY = re.compile(r"[^a-z0-9]+")


def _norm(text: str) -> str:
    # Space-padded, single-spaced, lowercased -> enables whole-phrase matching
    # by searching for " phrase " (so "soc" won't match inside "associate").
    return " " + _WORDY.sub(" ", (text or "").lower()).strip() + " "


def _contains(norm_text: str, phrase: str) -> bool:
    """Whole-word/phrase containment on a space-padded normalized string."""
    p = _WORDY.sub(" ", phrase.lower()).strip()
    return f" {p} " in norm_text


def _has_any(norm_text: str, phrases: list[str]) -> bool:
    return any(_contains(norm_text, p) for p in phrases)


def categorize(title: str) -> str | None:
    """Return the best-matching cyber category for a title, or None.

    Uses whole-phrase matching and prefers the most specific (longest) match.
    """
    t = _norm(title)
    best: str | None = None
    best_len = 0
    for cat, phrases in CATEGORIES.items():
        for p in phrases:
            if _contains(t, p) and len(p) > best_len:
                best, best_len = cat, len(p)
    return best


def is_cyber(title: str) -> bool:
    """True only for genuine cybersecurity roles.

    A title qualifies if it contains a strong cyber phrase. If it only matches
    a weak/generic signal AND looks like general software/other engineering,
    it is excluded so SWE roles don't leak in.
    """
    t = _norm(title)
    if _has_any(t, NEVER_CYBER):
        return False
    has_strong = _has_any(t, STRONG_CYBER)
    if has_strong:
        return True
    # No strong cyber phrase: reject anything that looks like general SWE/other.
    if _has_any(t, NON_CYBER_MARKERS):
        return False
    # Otherwise fall back to the broader core keywords (whole-word).
    return _has_any(t, CORE_KEYWORDS) or categorize(title) not in (None, *NON_SECURITY_CATEGORIES)


_PYTHON = re.compile(r"\bpython\b.*\b(engineer|developer|programmer)\b|\b(engineer|developer|programmer)\b.*\bpython\b", re.I)


def is_python(title: str) -> bool:
    """Python engineering roles ("Python Engineer", "Software Engineer, Python")."""
    return bool(title and _PYTHON.search(title)) and not _has_any(_norm(title), NEVER_CYBER)


_DEVOPS = ["devops", "dev ops", "site reliability", "sre", "platform engineer", "cloud engineer",
           "cloud infrastructure", "infrastructure engineer", "cloud operations", "kubernetes",
           "build and release", "release engineer", "cloud platform"]


def is_devops(title: str) -> bool:
    """DevOps / SRE / platform / cloud engineering roles."""
    t = _norm(title)
    return _has_any(t, _DEVOPS) and not _has_any(t, NEVER_CYBER)


def family_kind(title: str) -> str | None:
    """'cyber', 'devops' or 'python': which kind of role you're targeting this is."""
    if is_cyber(title):
        return "cyber"
    if is_devops(title):
        return "devops"
    if is_python(title):
        return "python"
    return None


def is_target(title: str) -> bool:
    """A role you're looking for: cybersecurity, DevOps / cloud, or Python engineering."""
    return family_kind(title) is not None


def is_entry_level(title: str) -> bool:
    """True if the title looks entry-level / early-career.

    A title with an explicit entry modifier qualifies. A title with NO
    seniority markers at all is treated as potentially entry-level too, so we
    don't over-filter roles that simply omit a level.
    """
    t = _norm(title)
    if _has_any(t, ENTRY_MODIFIERS):
        return True
    if _has_any(t, SENIOR_MARKERS):
        return False
    return True  # no level stated -> keep it


def seniority(title: str) -> str:
    t = _norm(title)
    if _has_any(t, ENTRY_MODIFIERS):
        return "entry"
    if _has_any(t, SENIOR_MARKERS):
        return "senior"
    return "unspecified"


# "II" / "Level 2" roles usually ask for ~2-4 years, which fits early career.
_EARLY_OK = ["ii", "level 2", "level ii", "tier 2", "tier ii", "l2"]
_EARLY_SENIOR = [m for m in SENIOR_MARKERS if m not in _EARLY_OK]


def early_career_level(title: str) -> str | None:
    """'entry', 'early', 'unspecified', or None if too senior for early career."""
    t = _norm(title)
    if _has_any(t, ENTRY_MODIFIERS) and not _has_any(t, _EARLY_SENIOR):
        return "entry"
    if _has_any(t, _EARLY_SENIOR):
        return None
    if _has_any(t, _EARLY_OK):
        return "early"
    return "unspecified"


# --- Job description signals ------------------------------------------------

_YEARS = re.compile(
    r"(\d{1,2})\s*(?:\+|plus)?\s*(?:-|–|to)?\s*(?:\d{1,2})?\s*\+?\s*years?"
    r"(?:\s+of)?(?:\s+(?:relevant|professional|related|hands-on|industry|"
    r"progressive|direct|work))*\s+(?:experience|exp)",
    re.IGNORECASE,
)

_NO_SPONSOR = re.compile(
    r"(?:not|unable to|cannot|can't|won't|will not|does not|do not)\s+"
    r"(?:be\s+able\s+to\s+)?(?:provide\s+|offer\s+)?(?:visa\s+|immigration\s+)?"
    r"sponsor|without\s+(?:the\s+need\s+for\s+)?(?:visa\s+)?sponsorship|"
    r"no\s+(?:visa\s+)?sponsorship|sponsorship\s+(?:is\s+)?not\s+(?:available|"
    r"offered|provided)|must\s+be\s+(?:a\s+)?(?:u\.?s\.?\s+)?citizen|"
    r"u\.?s\.?\s+citizenship\s+(?:is\s+)?required|green\s+card\s+holders?\s+only",
    re.IGNORECASE,
)

_CLEARANCE = re.compile(
    r"\b(?:ts\s*/\s*sci|top[\s-]+secret|secret(?:\s+or\s+(?:higher|above))?\s+"
    r"(?:security\s+)?clearance|(?:dod|interim|active|current)\s+secret|"
    r"active\s+(?:security\s+)?clearance|security\s+clearance|clearance\s+"
    r"(?:is\s+)?required|polygraph|sci\s+eligib|q\s+clearance|"
    r"(?:obtain|maintain|hold|possess)\s+(?:and\s+maintain\s+)?(?:a|an|the)?\s*"
    r"(?:active\s+)?(?:dod\s+|government\s+|federal\s+)?(?:security\s+)?clearance|"
    r"clearance\s+eligib|eligib\w*\s+(?:for|to\s+obtain)\s+(?:a\s+)?"
    r"(?:security\s+|government\s+)?clearance)",
    re.IGNORECASE,
)

# Employers whose business is military / defense / intelligence work, or that
# work mostly under direct federal government contracts. Matched as whole
# words in the company name ("Leidos Inc", "BAE Systems, Inc.").
DEFENSE_EMPLOYERS = (
    # Primes and big integrators
    "palantir", "leidos", "booz allen", "saic", "science applications international",
    "caci", "mantech", "lockheed", "northrop", "raytheon", "rtx", "general dynamics",
    "gdit", "bae systems", "l3harris", "l3 harris", "huntington ingalls", "hii",
    "peraton", "parsons", "kbr", "amentum", "v2x", "vectrus", "textron", "boeing",
    "sierra nevada", "mercury systems", "elbit", "leonardo drs", "kratos",
    "aerovironment", "curtiss wright", "ball aerospace", "general atomics",
    "collins aerospace", "pratt whitney", "honeywell aerospace", "united launch alliance",
    "babcock", "qinetiq", "thales", "rheinmetall", "cubic", "jacobs engineering",
    "jacobs solutions",
    # Federal IT / consulting arms and government-first firms
    "accenture federal", "deloitte government", "ibm federal", "unisys federal",
    "maximus federal", "guidehouse", "icf", "perspecta", "noblis", "sev1tech",
    "two six technologies", "two six labs", "chenega", "akima", "telos", "galois",
    "carahsoft", "salient crgt", "systems planning and analysis", "govini",
    "second front", "agile defense", "onebrief", "chaos industries", "gallatin ai",
    # FFRDCs and national labs
    "mitre", "aerospace corporation", "johns hopkins applied physics", "jhuapl",
    "applied physics laboratory", "sandia", "lawrence livermore", "los alamos",
    "oak ridge national", "gtri", "georgia tech research institute",
    # Defense-tech startups and space / ISR
    "anduril", "shield ai", "rebellion defense", "epirus", "hermeus", "saronic",
    "castelion", "skydio", "vannevar labs", "hadrian", "true anomaly", "spacex",
    "relativity space", "redwire", "blacksky", "maxar", "hawkeye 360", "hawkeye360",
    # Government itself
    "us army", "us navy", "us air force", "department of defense",
    "national security agency", "nsa", "cia",
)
_DEFENSE_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(n) for n in sorted(DEFENSE_EMPLOYERS, key=len, reverse=True))
    + r")\b", re.IGNORECASE)

# Posting text that says the work itself is for the military, intelligence
# community or a federal agency. Kept narrow on purpose: boilerplate such as
# "trusted by commercial and government customers" does not count.
_GOV_WORK = re.compile(
    r"\b(?:department\s+of\s+defense|dod\s+(?:8570|8140|customers?|clients?|"
    r"programs?|contracts?|missions?|environments?|systems)|intelligence\s+community|"
    r"(?:u\.?s\.?|united\s+states)\s+(?:army|navy|air\s+force|marine\s+corps|space\s+force)|"
    r"military\s+(?:customers?|clients?|programs?|operations|branches)|warfighters?|"
    r"national\s+security\s+(?:customers?|missions?|clients?)|"
    r"defense\s+(?:industrial\s+base|contractors?|customers?|agencies)|"
    r"(?:dhs|disa|nga|nro|dia|darpa)\s+(?:customers?|clients?|programs?|contracts?)|"
    r"itar|il[456]|public\s+trust)\b",
    re.IGNORECASE,
)


# Names that say it outright: "Agile Defense", "XYZ Federal", "ABC Government
# Solutions". Credit unions ("Navy Federal") are banks, not contractors.
_DEFENSE_NAME = re.compile(
    r"\b(?:defen[cs]e|federal|government\s+(?:solutions|services|systems)|"
    r"aerospace\s+(?:and|&)\s+defen[cs]e)\b", re.IGNORECASE)


# Short names that are only safe to match when they're the whole name.
_DEFENSE_EXACT = {"jacobs", "drs", "spa", "aecom", "sierra space", "ensco", "sos international",
                  "sosi", "bluehalo", "blue halo", "parsons corporation", "mission technologies"}


def is_defense_employer(company: str | None) -> bool:
    """Military / defense / intelligence contractors, labs and agencies, by name."""
    if not company:
        return False
    name = company.replace("&", " ")
    bare = re.sub(r"[^a-z0-9 ]", "", name.lower())
    bare = re.sub(r"\s+(inc|llc|corp|corporation|co|ltd|group|holdings)$", "", bare.strip())
    if bare in _DEFENSE_EXACT:
        return True
    if _DEFENSE_RE.search(name):
        return True
    return bool(_DEFENSE_NAME.search(name)) and "credit union" not in name.lower()


def government_work(title: str | None, description: str | None) -> str | None:
    """The phrase showing the job is for the military or a federal agency."""
    m = _GOV_WORK.search(f"{title or ''}\n{description or ''}")
    return m.group(0) if m else None


def min_years_required(description: str | None) -> int | None:
    """The first 'N years of experience' figure in the JD, or None.

    The first one is used because JDs usually state the core requirement
    before tool-specific or "preferred" extras ("3+ years ... 1 year of Splunk").
    """
    if not description:
        return None
    for m in _YEARS.finditer(description):
        n = int(m.group(1))
        if 0 < n <= 20:
            return n
    return None


def says_no_sponsorship(description: str | None) -> bool:
    return bool(description and _NO_SPONSOR.search(description))


def requires_clearance(description: str | None, title: str | None = None) -> bool:
    """Secret / Top Secret / TS-SCI / polygraph / "obtain a clearance" jobs."""
    text = f"{title or ''}\n{description or ''}"
    return bool(text.strip() and _CLEARANCE.search(text))


# --- Location and employer type ---------------------------------------------------

_NON_US = re.compile(
    r"\b(canada|toronto|vancouver|montreal|ontario|united kingdom|uk|london|england|scotland|"
    r"ireland|dublin|germany|berlin|munich|france|paris|spain|madrid|barcelona|portugal|lisbon|"
    r"netherlands|amsterdam|poland|warsaw|india|bangalore|bengaluru|hyderabad|pune|mumbai|delhi|"
    r"gurgaon|chennai|singapore|australia|sydney|melbourne|japan|tokyo|israel|tel aviv|mexico|"
    r"brazil|sao paulo|argentina|colombia|philippines|manila|korea|seoul|china|beijing|shanghai|"
    r"hong kong|taiwan|emea|apac|latam|europe|switzerland|zurich|sweden|stockholm|denmark|norway|"
    r"finland|romania|czech|prague|serbia|ukraine|uae|dubai|south africa|new zealand|costa rica|"
    r"vietnam|indonesia|malaysia)\b", re.IGNORECASE)
_US = re.compile(
    r"(?i:\b(?:united states|usa|u\.s\.?|us)\b)|"
    r"\b[A-Z][A-Za-z .]+,\s*(?:A[KLRZ]|C[AOT]|D[CE]|FL|GA|HI|I[ADLN]|K[SY]|LA|"
    r"M[ADEINOST]|N[CDEHJMVY]|O[HKR]|PA|RI|S[CD]|T[NX]|UT|V[AT]|W[AIVY])\b")


def is_us_location(loc: str | None) -> bool:
    """Unknown or plain 'Remote' counts as US; explicit foreign places don't."""
    if not loc:
        return True
    return bool(_US.search(loc)) or not _NON_US.search(loc)


# Agencies placing people at client sites (Indeed was full of them). The big
# consultancies that hire their own staff are kept.
_AGENCY = re.compile(
    r"(?i)\b(staffing|consultancy|consultants|consulting|infotech|info tech|it services|"
    r"manpower|resources|placement|recruit\w*|outsourc\w*|talent|workforce|teksystems|"
    r"apex systems|insight global|robert half|kforce|randstad|adecco|cognizant|infosys|wipro|"
    r"hcl|tech mahindra|collabera|mastech|compunnel|ltimindtree|igate)\b")
_REAL_FIRM = re.compile(
    r"(?i)\b(deloitte|accenture|kpmg|pwc|pricewaterhouse|ernst|booz|mckinsey|bain|"
    r"boston consulting|guidehouse|protiviti|grant thornton|crowe|rsm|bdo|slalom|capgemini|"
    r"mandiant|optiv|kroll|palo alto|crowdstrike|ibm|microsoft|google|amazon|cisco|oracle)\b")


def is_staffing_agency(name: str | None) -> bool:
    return bool(name) and bool(_AGENCY.search(name)) and not _REAL_FIRM.search(name)
