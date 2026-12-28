# Testing Job Desk Autofill

About 15 minutes. Nothing here submits an application: the extension never
presses Submit, so you can stop at any point.

## 1. Start Job Desk

In PowerShell, from `C:\Users\Francis\Job-Search`:

```powershell
.venv\Scripts\python -m jobagent serve
```

Leave it running. The dashboard is at http://127.0.0.1:8000.

## 2. Install (or reload) the extension

1. Open `chrome://extensions` (Edge: `edge://extensions`).
2. Turn on **Developer mode** (top right).
3. Already installed? Click the **reload** arrow on the Job Desk Autofill card.
   Not installed? Click **Load unpacked** and choose
   `C:\Users\Francis\Job-Search\extension`.
4. Click the puzzle-piece icon in the toolbar and **pin** Job Desk Autofill.

## 3. Set up your profile (first time only)

The profile page opens on install (or right-click the icon > **Options**).

1. **Choose resume**: pick your resume PDF or .docx. Check the highlighted
   fields it filled in and fix anything wrong.
2. Fill in the rest: **Willing to relocate?**, **US citizen?** (No), **Salary
   expectation**, **Earliest start date**.
3. Click **Save profile**.

## 4. Allow it on all sites (once)

Click the extension icon on any web page and click **Allow on all sites**.
Without this it can't fill forms embedded from Greenhouse or Workday, or the
tab Jobright opens when you click Apply Now.

## 5. Test A: Autofill from the dashboard

1. On the dashboard (Today), click a job from Greenhouse, Lever or Ashby
   (its link starts with `job-boards.greenhouse.io`, `jobs.lever.co` or
   `jobs.ashbyhq.com`).
2. Click **Autofill application**.

Expected: the application opens as a **new tab in this same browser window**
(your profile, your sign-ins). About 3 seconds after it loads, fields fill in:
green outline = filled, red = needs you, and a dark box at the bottom right
says how many. Your resume is attached. The extension icon shows a number
badge.

If the icon shows a red **!**, click it: it usually means step 4 wasn't done.

## 6. Test B: A job from Jobright

1. Open any job on jobright.ai.
2. Click the extension icon. Expected: the job title, company, salary, and
   any warnings (U.S. citizens only, clearance, defense employer, no
   sponsorship).
3. Click **Add to my tracker**. Expected: "Saved to your tracker: #1 on
   today's list". Check the dashboard: it's at the top of Today.
4. Click **Apply Now** on Jobright. The employer's application opens in a new
   tab.
5. Click the extension icon there. Expected: "In your tracker, opened from
   the job you saved".
6. Click **Fill this page**.

## 7. Test C: Any application page

On any application form, press **Alt+Shift+F** (or click the icon, then **Fill
this page**). On multi-page forms like Workday, press it again after each
**Next**.

## 8. After you submit

Click the icon and **I submitted it: mark applied**. Expected: the job moves to
the dashboard's Applications tab with a follow-up date 10 days out.

## What to send me if something's wrong

- The job's link.
- What the popup said, or a screenshot of the form with the red outlines.
- Any red text on `chrome://extensions` under Job Desk Autofill (click
  **Errors**).
