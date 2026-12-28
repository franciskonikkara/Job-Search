# Job Desk

A personal job-search agent for early-career cybersecurity roles that need
H-1B sponsorship or OPT / STEM OPT. Every morning it finds new postings,
picks the top 50 (80% regular employers, 20% startups and unicorns), has
Claude tailor a resume, answers and outreach for each, and finds people at
each company to contact. You review everything on one screen, press Submit
on applications yourself, and approve each email before it goes out. Every
step is logged in one database, exported to Excel.

Runs on your own computer. Nothing is hosted, and the app never logs in to
LinkedIn or any job site.

## A day

| Step | What happens | Tool | AI? |
|---|---|---|---|
| 1. Find | ~50,000 postings scanned from company job boards (Greenhouse, Lever, Ashby, Workday, SmartRecruiters), SimplifyJobs, VC portfolio boards and Jobright's lists. Only cybersecurity titles from employers with a visa path (H-1B history, E-Verify, or a startup) are kept. | `find.py` | No |
| 2. Rank | Filters (your roles, early career, years asked, no "no sponsorship" / clearance, US), a 0-100 score, then 50 jobs: 40 regular + 10 startup/unicorn, max 3 per company. Closed postings are replaced. | `rank.py` | No |
| 3. People | A recruiter, a hiring manager and a team member per company, with a verified work email where possible. | `contacts.py` | No |
| 4. Tailor | For each job: a resume built only from your master resume (fact-checked, scored toward 80), a cover letter, answers to common questions, a fit verdict with quotes from the posting, and an email or LinkedIn note per person. | Claude Code (`daily-jobs` skill) | Yes, on your Claude subscription |
| 5. Review | One screen: score, fit, resume, answers, people, drafts. **Autofill** opens Chrome with the form filled; you press Submit. **Send** asks before sending each email. | Dashboard | No |
| 6. Track | Applications, follow-up drafts after 10 days, replies read from your inbox update each application. Excel log rewritten after every run. | `outreach.py`, `excel.py` | No |

"Startups and unicorns" means: YC companies that are hiring, current US
unicorns (private, $1B+, from Wikipedia's list), and companies on VC
portfolio boards. Companies that went public or were acquired count as
regular employers. If there aren't 10 good startup jobs, the rest are filled
with regular ones and the day's note says so. Change the mix in Settings.

## Setup (once)

```powershell
cd C:\Users\Francis\Job-Search
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

Reference data (H-1B sponsors, E-Verify employers, known job boards). If you
have the archived first version:

```powershell
.venv\Scripts\python -m jobagent import-v1 _archive\v1-data\jobcopilot.db
```

Otherwise, from scratch:

```powershell
.venv\Scripts\python -m jobagent import-uscis "data\reference\Employer Information_24-26.xlsx" "data\reference\Employer Information21-23.xlsx"
.venv\Scripts\python -m jobagent refresh-everify
```

Your profile and master resume live in `data\profile.json` (edit in
Settings). Optional keys go in `.env` (copy `.env.example`):

- **Finding people**: `HUNTER_API_KEY` (verified emails, 25 free searches a
  month), `APOLLO_API_KEY`, or `BRAVE_API_KEY` (public LinkedIn profile
  search results, 2,000 free queries a month). Without any, each job still
  gets LinkedIn and Google search links, and you can add people by hand.
- **Sending email**: `SMTP_*` (for Gmail, an app password). Without it, the
  Open in mail app button opens each draft in your mail program.
- **Reading replies**: `IMAP_*` (the same Gmail app password works).

Claude Code must be signed in once: run `claude`, then `/login`.

## Run it

Dashboard:

```powershell
.venv\Scripts\python -m jobagent serve
```

Then open http://127.0.0.1:8000. Buttons on Today: **Find new jobs**,
**Rebuild list**, **Find people**, **Tailor with Claude**, **Load results**.

The whole day in one go (what the scheduled task runs):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run_daily.ps1
```

Every morning at 6:30:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\register_daily_task.ps1 -Time 06:30
```

**Browser extension.** `extension/` fills applications in your everyday Chrome or Edge from your resume (PDF or Word), and uses Job Desk's tailored resume and answers for jobs in your list. See [extension/README.md](extension/README.md) to install it.

**What's left out.** Jobs that ask for a security clearance (Secret, Top Secret, TS/SCI, polygraph), defense, military and intelligence contractors (Palantir, Leidos, Anduril and others), and jobs for federal agencies or the military. Both can be turned off in Settings.

Single steps: `python -m jobagent find | rank | contacts | export | ingest | excel | follow-ups | replies | score PICK_ID | autofill PICK_ID`.

## Saving jobs you find yourself

Settings → drag **Save job** to your bookmarks bar. On any job page (LinkedIn
while signed in, Jobright, a company site), click it: the job goes to the top
of today's list and is tailored on the next run. It only reads the page open
in your browser.

## Honest limits

- A resume score of 80 isn't always reachable truthfully. Claude stops at 3
  revisions or when the remaining gaps are skills you don't have; the
  resume checks flag anything not in your master resume.
- Jobright and some VC-board listings come without a description. They rank
  lower; paste the description on the job to tailor it.
- H-1B numbers are sponsorship history, not a promise. Company names are
  matched across sources by name, so a match can occasionally be wrong.
- Some Workday sites rate-limit quickly; they're paused for an hour and
  retried next run.
- People search depends on the API keys you add. Emails are never guessed.

## Layout

```
jobagent/          the app (Python)
  find.py          step 1     sources/  job boards, feeds, startup lists
  rank.py          step 2     contacts.py  step 3
  tailor.py        step 4 hand-off to Claude, and loading the results
  outreach.py      drafts, sending, follow-ups, replies
  autofill.py      Chrome form filling (stops before Submit)
  excel.py         data/job-log.xlsx
  db.py            the database (data/jobagent.db)
  web.py           dashboard API; web/ is the page
.claude/skills/daily-jobs/SKILL.md   what Claude does in step 4
scripts/           daily run and Task Scheduler setup
data/              everything personal (git-ignored)
```

The first version is on the `archive/v1` git branch; its data is in
`_archive/v1-data/`.
