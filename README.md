# Summer '27 Hunter

[![ci](https://github.com/athacoder/summer27-hunter/actions/workflows/ci.yml/badge.svg)](https://github.com/athacoder/summer27-hunter/actions/workflows/ci.yml)

A local internship hunter. It pulls internships from public job-board APIs every 6 hours, ranks them against a profile, flags the ones a candidate can't apply to (PhD-only, final-year-only, wrong region, already closed), tracks applications, builds a tailored one-page LaTeX resume per role, and fills application forms in Chrome. The user reviews and presses Submit; nothing is ever submitted or sent automatically.

It runs on one laptop at no cost: no accounts, no paid APIs, no scraping behind logins. Free-text answer drafts use a local Ollama model.

**Scale (2026-12-16):** 15,188 postings tracked from 12 sources, including 145 company boards on Greenhouse, Lever, Ashby, SmartRecruiters and Workday. 141 Python and 17 JavaScript tests.

```
public APIs ──► sources.py ──► rules.py (internship? region? term? eligibility?) ──► SQLite
                                                                                     │
  Chrome extension ◄── FastAPI dashboard ◄── picks.py (fit score) ◄── verify.py (re-checks every result)
        │                       │
   fills the form        tailor.py (one-page resume per job, compiled with pdfLaTeX)
```

## Setup

```powershell
python -m pip install -r requirements.txt
npm ci                                   # only for the JavaScript tests
copy profile.example.json profile.json   # then fill in your own details
```

`profile.json` is git-ignored; it holds contact details, education, skills, resume paths and saved answers. Everything the tool collects goes to `data/`, also git-ignored.

## Start

1. Run `start.bat` (or `python -m hunter.server`). It opens the dashboard at http://127.0.0.1:8777. If the data is more than 6 hours old it refreshes first (about 4 minutes), then every 6 hours while the window stays open.
2. Install the extension once: open `chrome://extensions`, turn on **Developer mode**, click **Load unpacked**, and pick the `extension` folder.
3. On the dashboard, press **Apply ↗** on a job. The application page opens, the extension fills it and attaches the resume chosen in the row, and a panel lists what's left (outlined in orange). Answer those, check everything, and press the site's Submit. The tracker marks the job applied when you submit, or you can press **Mark applied**.

On any other application site (a company's own careers page, iCIMS, Internshala), press <kbd>Alt</kbd>+<kbd>Shift</kbd>+<kbd>F</kbd> or the extension's **Fill this page** button.

## What it does

| Part | Where | What |
|---|---|---|
| Lists | `hunter/lists.py` | Five more community lists on GitHub: vanshb03, zshah101, speedyapply (US and international), zapply. Entries behind a list's redirect link are matched to known jobs by company and title; India and remote ones are followed to the employer's page. |
| Daily digest | `hunter/daily.py` | `python -m hunter.daily`: refresh, self-check, then `data/digests/YYYY-MM-DD.md` with new India/remote jobs best match first, tracked jobs that closed, and when each source last changed. |
| Tailored resume | `hunter/tailor.py` | `find`, `brief`, `new`, `build` a resume for one job (see below). The extension then uploads that PDF for that job. |
| Sources | `hunter/sources.py`, `hunter/boards.json` | Simplify's Summer 2027 list (GitHub); Greenhouse, Lever, Ashby and SmartRecruiters public posting APIs; Workday career-site JSON; amazon.jobs; remote internships open to India from the Himalayas public API (developer, data and research roles only; Apply opens the Himalayas page, as its API terms ask). All 153 sources (145 company boards) answered on 2026-12-16. Roles counted as your field: AI/ML, data science and analytics, and software of every kind (frontend, backend, full stack, web, Python, Java, mobile, automation). |
| Rules | `hunter/rules.py` | Internship or not; India / remote / abroad; Summer 2027, off-cycle or past; PhD-only, Master's-only, final-year-only and 6-month-January flags; match score from your skills; which resume fits. |
| Store | `hunter/db.py` → `data/hunter.db` | Merges the same posting seen in two sources, keeps the ATS copy (it has the description), marks closed jobs inactive. |
| Dashboard | `web/` | Filters, match scores, resume choice per job, status tracker, job details, notes, answer drafting, more-sources links, self-check report. |
| Extension | `extension/` | Fills Greenhouse, Lever, Ashby, Workday, SmartRecruiters and generic forms. Attaches the resume. Never clicks Submit and never ticks consent boxes. |
| Drafts | `POST /api/draft` | Writes an answer to a free-text question from the facts in `profile.json` using qwen2.5:7b, then a second pass lists claims the facts don't support and rewrites without them. |
| Self-check | `hunter/verify.py` | Runs after every refresh (see below). |

## The self-check loop

After every refresh, and whenever you press **Run self-check**, `verify.py` re-derives each result a second way:

- **Region tags**: re-checked with a separate list of Indian cities and states. Any disagreement fails the check.
- **Internship tags**: every stored ATS title must contain intern, co-op, apprentice or trainee.
- **Still open**: the top 20 India and remote jobs are re-fetched one by one through a different endpoint than the board listing. Closed ones (404/410, or the board no longer lists them) are hidden. Bot walls (403) count as "unknown", not closed.
- **Data integrity**: https links only, and no two active rows share a company, ATS job id (requisition number, UUID or numeric id) and title. It also lists postings whose two sources disagree on the role itself, not just on a "Summer 2027" or city suffix.
- **Profile**: your phone, email, LinkedIn, GitHub and GPA are compared with your resume `.tex`, and guessed fields are listed.
- **Resumes**: each file must be a real PDF and no older than its `.tex` source.
- **Unit tests**: 141 Python tests and 17 JavaScript tests, including a copy of a live Lever form captured on 2026-12-03 and one regression test for every confirmed finding of both independent reviews.

Run it by hand:

```powershell
python -m hunter.verify
```

## Keep in mind

- **Most Indian Summer 2027 postings come late.** On 2026-12-03 only about 40 of 4,200 tracked internships were in India. Most Summer 2027 India roles open from January to March 2027, and many go through college placement cells instead. Check the **More sources** tab (Internshala, LinkedIn, Unstop, Google, Microsoft) weekly; those sites have no public API, or their terms forbid scraping.
- **Abroad roles need a visa.** US internships for Indian undergraduates rarely sponsor one. They're hidden by default; tick **Abroad** to see them.
- **Captchas stay with you.** Lever's form has an hCaptcha on Submit, and Workday needs an account per company.
- **Check `profile.json` once.** List any field you are unsure of under `_unconfirmed`; the self-check reports them.
- **Compile resumes with ligatures off.** pdfLaTeX writes "fi" and "ff" as single glyphs that resume parsers misread ("veriﬁer"). Each resume `.tex` needs `microtype` with `\DisableLigatures[f]`; `tailor new` adds it, and the self-check flags any resume PDF that still has them.

## A resume for one job

```powershell
python -m hunter.tailor find hevo
```

```powershell
python -m hunter.tailor brief <key>
```

`brief` writes `data/tailor/<slug>.md`: the posting text, and how many of its keywords each of your `.tex` resumes already covers. `new <key>` copies the best one to `resumes\tailored\Atharva_S_Resume_<Company>_<Role>.tex` for editing. `build <key>` compiles it, warns if it runs past one page, and attaches it to that job.

Compiling needs a LaTeX engine. Install one of these once (both free):

```powershell
winget install MiKTeX.MiKTeX
```

or set `HUNTER_LATEX` to the full path of `tectonic.exe` or `pdflatex.exe`.

## Picks and email drafts

```powershell
python -m hunter.picks
```

Scores every open India, remote, and abroad-with-sponsorship internship. A score starts at 100 and loses points for named reasons (wrong field, skills your resumes lack, a 6-month or off-cycle term, a 2027-batch-only role, remote with no country, abroad). Each reason is shown on the Picks tab. Up to 50 picks, at most 3 per company: tier A is 90 and above, tier B fills the rest down to 60. Before a role is picked, its posting is checked to confirm it is still open; closed ones are marked inactive. Each pick gets its own one-page resume in `resumes\tailored\`. The Skills rows are reordered for the posting, and a skill is added only if another of your resumes already lists it in its Skills section.

```powershell
python -m hunter.outreach
```

Writes one cold-email draft per pick company, but only to an address the company publishes: a hiring address (careers@, jobs@, hr@…) on its own site or in its job ad, or failing that a general inbox (hello@, contact@) that the page does not label as support or sales. The page each address came from is recorded. Personal addresses are never collected. Drafts are `.eml` files in `data\outreach\` (resume attached; they open as unsent drafts in Outlook or Thunderbird) plus a Gmail compose link. **Nothing is sent.** Send each email yourself, then press *Mark sent*. Drafts can also be saved to your Gmail; the Picks and Emails tabs then link straight to them (attach the resume there before sending, because the Gmail drafts carry text only). An address the page reserves for one purpose, such as accommodation requests, is never used. Company websites are listed in `data\company_domains.json`; add a line for a company that shows "website unknown".

`python -m hunter.daily` runs both after the refresh and adds the pick list to the digest.

### Remote

The Remote tab lists remote programs open to students in India (Google Summer of Code, LFX Mentorship, SPAR, Summer of Bitcoin), each with dates and rules copied from its official page, plus the programs that were checked and ruled out and why. Edit `data\remote_programs.json` to add one. Below them are the remote picks, scored like every other pick.

If the resume `.tex` sources are missing from the resumes folder, picks that already have a tailored PDF keep it, new picks get the ready-made PDF for their field, and the skills check reads the PDFs instead.

### Every morning

The Windows scheduled task "Summer27 Hunter daily" runs `daily.bat` at 08:00. If the laptop was off or asleep at 08:00, it runs at the next start. The log is `data\digests\last_run.log`, and the digest is `data\digests\YYYY-MM-DD.md`. `daily.bat` calls the `python` on PATH. To stop it:

```powershell
Unregister-ScheduledTask -TaskName "Summer27 Hunter daily" -Confirm:$false
```

## Add a company

Find the board token in the company's careers URL (for example `jobs.lever.co/<token>` or `boards.greenhouse.io/<token>`) and add it to the right list in `hunter/boards.json`. The next refresh picks it up, and the self-check reports the board if it fails.

## Tests

```powershell
$env:HUNTER_PROFILE = "profile.example.json"   # or your own profile.json
python -m pytest -q tests
```

```powershell
npm test
```

## Licence

MIT. Job data belongs to the boards it comes from; this tool stores it only locally.
