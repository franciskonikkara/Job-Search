# Job Desk Autofill (browser extension)

Fills job applications from your resume. Works in Chrome, Edge, Brave and other
Chromium browsers. It never presses Submit or Next and never ticks consent boxes:
you check every answer and submit yourself.

## Install

1. Open `chrome://extensions` (Edge: `edge://extensions`) and turn on **Developer mode**.
2. Click **Load unpacked** and pick this `extension` folder.
3. The profile page opens. Choose your resume (PDF, .docx or .txt), check what it
   read, fix anything wrong, and click **Save profile**. Or click **Copy from Job Desk**.
4. Pin the extension. In the popup, click **Allow on all sites** once, so it can
   fill forms that company sites embed from Greenhouse, Workday and others.

## Jobright, LinkedIn and other job pages

Open a job and click the extension. It reads the job (title, company, location,
description; on Jobright also salary and its citizens-only / clearance / H-1B
flags) and warns you about clearance, citizenship, defense-employer and
no-sponsorship jobs before you spend time on them.

1. **Add to my tracker** saves it to Job Desk, at the top of today's list. The next
   Claude run tailors a resume for it.
2. Click **Apply Now** on Jobright. The employer's application opens in a new tab,
   and the extension remembers which job it belongs to.
3. On the application, click **Fill this page**. It uses that job's tailored resume
   when there is one, otherwise your resume.
4. Submit it yourself, then click **I submitted it: mark applied**. That logs the
   application in Job Desk (if you never saved the job, this saves it too).

## Use

Open an application and click **Fill this page**, or press **Alt+Shift+F**.

- Green outline: filled. Red outline: required, and it had no answer for it.
- Your resume file is attached to the resume upload.
- Work authorization, sponsorship, relocation, EEO questions and dropdowns
  (including Greenhouse's type-to-search ones) are answered from your profile.
- Free-text questions get your saved answers when the wording matches.
- On multi-page forms (Workday), fill again after each Next.

When the Job Desk app is running (`.venv\Scripts\python -m jobagent serve`) and the
page is one of your daily picks, it uses that job's tailored resume, cover letter
and drafted answers instead. After you submit, **I submitted it: mark applied**
logs it in Job Desk.

## Privacy

Your profile and resume stay in the browser's extension storage. The only
network request is to Job Desk on your own computer (127.0.0.1:8000).
