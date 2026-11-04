---
name: daily-jobs
description: Prepare today's curated cybersecurity job list for Francis - tailor a resume, write referral messages and a short cover letter for every pick. Use when asked to run the daily job search, tailor today's jobs, or when invoked by the scheduled daily task.
---

# Daily jobs

The app (backend/) has already gathered jobs and curated today's list. Your job
is the writing: for every pick, a tailored resume, referral messages, and a
short cover letter. You never apply, send messages, or visit LinkedIn.

## 1. Get today's picks

Arguments: `$ARGUMENTS`

- If the arguments contain `scheduled`, the wrapper script already ran
  `prepare` and will run `ingest` after you finish. Skip straight to step 2.
- Otherwise (interactive run), from the `backend/` folder run
  `.venv/Scripts/python.exe -m app.cli prepare` (add `--no-jobspy` if the user
  wants it quick). It prints the path of `picks.json`.

The file is `backend/data/daily/<YYYY-MM-DD>/picks.json` (today's date). It
contains `candidate.resume_text` (the master resume, the ONLY source of facts)
and `picks`: each has `pick_id`, `company`, `title`, `description`,
`matched_skills`, `missing_skills`, `contacts`, and `output_file`.

If `picks` is empty there is nothing to do; say so and stop.

## 2. Write one output file per pick

Split the picks into batches of about 10 and hand each batch to a subagent
(Agent tool) so they run in parallel. Give each subagent: the path to
`picks.json`, its list of `pick_id`s, and these instructions verbatim from
"Rules" and "Output" below. Skip a pick whose `output_file` already exists.

### Rules (non-negotiable)

1. **No fabrication.** Every employer, title, date, degree, certification,
   tool, number, and project must already be in `candidate.resume_text`. Never
   add a skill from `missing_skills`. Never invent metrics.
2. **Tailor by selection and wording, not invention:**
   - Rewrite the summary (3 lines max) for this exact role and company, using
     the JD's own terms where the resume genuinely supports them.
   - Order the skills section so the JD's priorities come first; drop
     unrelated skills to keep it focused.
   - Within each job, put the bullets most relevant to this JD first, and
     rephrase them with the JD's vocabulary when it is accurate (e.g. resume
     says "triaged alerts in Sentinel", JD says "SIEM alert triage" ->
     "Triaged SIEM alerts in Microsoft Sentinel").
   - Choose the 2-3 most relevant projects.
3. Keep every employer and both degrees. Target one page: about 450-650 words.
4. If the JD is empty or very short, tailor to the title and company only.

### Output

Write `output_file` (exact path from the pick) as JSON:

```json
{
  "resume_markdown": "...",
  "cover_letter": "...",
  "referrals": [
    {"name": "...", "linkedin_url": "...", "kind": "...", "subject": "...", "message": "..."}
  ]
}
```

- `resume_markdown` uses only this Markdown:
  `# Full Name`, then one contact line (`City, ST | phone | email | linkedin | github`),
  `## SECTION` headings (SUMMARY, SKILLS, EXPERIENCE, PROJECTS, EDUCATION,
  CERTIFICATIONS), `### Title | Company | Dates` for each role, `- ` bullets,
  `**bold**` sparingly. No tables, no columns, no emojis.
- `cover_letter`: 150-220 words, plain text, specific to the company and role,
  same no-fabrication rule. Sign with the candidate's name.
- `referrals`: one entry per person in `contacts` (max 3, in the given order).
  - Use `name`, `linkedin_url` and `kind` from the contact.
  - `message`: a LinkedIn message under 600 characters to someone already
    connected. Name the exact role and company, one concrete reason the
    candidate fits (from the resume), and a low-pressure ask: a referral, or a
    few minutes of advice. Warm and specific, not salesy. `subject` can be "".
  - Recruiters: ask about the role and hiring timeline rather than for a
    referral.
  - If `contacts` is empty, write ONE entry with `name` "", `kind`
    "Cold connection note", `linkedin_url` null and a connection note under 300
    characters addressed "Hi {first name}," for a recruiter or hiring manager
    the candidate will find via the app's search links.
- The candidate needs H-1B sponsorship; do not mention visas in messages or
  the cover letter.

## 3. Finish

- Interactive run: from `backend/` run `.venv/Scripts/python.exe -m app.cli ingest`
  and report its `updated` / `missing` / `errors`.
- Scheduled run: just report how many output files you wrote and any picks you
  skipped and why.
