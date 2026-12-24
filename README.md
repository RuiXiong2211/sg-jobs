# SG tech jobs

**Try it live: https://sgtechjobs.github.io/**

A page of tech jobs in Singapore and remote that runs on your own computer and refreshes itself twice a day.

![Searching for forward deployed roles, sorted by pay](docs/demo.gif)

**Watch with sound (46 seconds, narrated, example data):**

https://github.com/user-attachments/assets/f71b292f-f7dc-40ea-91be-fcd92fde534c

## What it does

- **Reads jobs from the source.** It reads companies' own hiring systems (Greenhouse, Ashby, Lever, SmartRecruiters, Workable, Workday and others), MyCareersFuture, Hacker News' monthly "Who is hiring?" thread and Levels.fyi's job listings, then keeps the tech and finance roles in Singapore, remote, or open to APAC.
- **Tech or finance.** A switch at the top flips between tech jobs and finance jobs (FP&A and business finance, analysis, accounting, treasury, audit and risk, tax, investment and banking, finance systems). Tick single roles under Role.
- **Filters and sorting.** Search, pay, location, role, level and posting-date filters in a sidebar, with any you change shown as chips. Sort by newest or highest pay. Every job links to the company's pay data on Levels.fyi.
- **Tracks your applications.** Shortlist jobs, keep notes, and track them under **My applications**. With Gmail connected, emails about your applications are suggested as status updates.
- **Lists the sites it can't read.** The **Other job sites** tab links to sites whose rules don't allow automated reading, such as LinkedIn and Careers@Gov, so you can check them yourself. Add any job you find there with **Add a job link**.

## Set up on a new computer

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then clone this repo. uv installs the right Python by itself.
2. Copy `profile.example.json` to `profile.local.json`, then add your resume paths, monthly pay target, answers to common application questions and any companies to hide. Git ignores this file.
3. Fetch the first jobs with `uv run --no-dev fetch.py`. This takes a few minutes.
4. Turn on the twice-daily fetch (9am and 9pm) with `uv run --no-dev schedule.py`. Add `--remove` to turn it off. It runs only while the computer is on. On Linux it prints a crontab line to add instead.
5. Double-click `start.command` on a Mac or `start.bat` on Windows. The page opens at http://127.0.0.1:8799. Only your computer can reach it. **Fetch now** at the top refreshes jobs at any time.

Everything stays on your computer. The app only contacts the job sites it reads, Levels.fyi, and Gmail if you connect it. Job statuses and notes are stored in `data/`, which isn't shared between computers.

## Reading the list

- **Pay** is in S$ a month, with the yearly figure beside it. Jobs from MyCareersFuture show the range the employer posted. Jobs tagged "via Levels.fyi" show Levels.fyi's base pay, converted from USD, which can be an estimate. Jobs with no pay listed are included unless you untick that box under the pay filter.
- **"via …" tags** say where a job came from. A job without one came from the company's own careers site. **Agency** marks a recruiter's posting. The same job found in two places is shown once.
- **"Couldn't refresh N sources"** is normal. Some sites rate-limit or block now and then, and their jobs from the last good fetch stay listed. **See which** shows them on the Companies tab.

## Connect Gmail (optional)

Each fetch also reads the last 30 days of Gmail for emails about your applications: confirmations, rejections, interview invites and offers. They show under **My applications** with a suggested change, such as "Mark rejected and add note". Nothing changes until you click. The app asks Google for read-only access, so it can't send, delete or label mail.

Set it up once:

1. In [Google Cloud console](https://console.cloud.google.com/), create a project, then enable the **Gmail API** under *APIs & Services → Library*.
2. Open *Google Auth Platform*, choose **Get started**, name the app (say, sg-tech-jobs), choose **External**, and enter your email.
3. Under *Audience*, choose **Publish app**. If it stays in Testing, Google signs you out every 7 days.
4. Under *Clients*, create a **Desktop app** client, download its JSON file and save it as `data/google_client.json`.
5. Run `uv run mail.py --connect` and sign in. Google warns that the app isn't verified, because you made it yourself. Choose *Advanced → Go to sg-tech-jobs*.

To check mail now, run `uv run mail.py`. To disconnect, run `uv run mail.py --disconnect`, then remove the app at [Google account permissions](https://myaccount.google.com/permissions). The sign-in token is kept in `data/`, which Git ignores.

## Apply with Claude

You need [Claude Code](https://claude.com/claude-code) and the Claude in Chrome extension, plus your resumes and answers in `profile.local.json`.

1. Shortlist jobs in the app.
2. Open Claude Code in this folder and say "prepare my shortlist".
3. Claude picks a resume for each job, fills in the application in Chrome and stops before Submit. It asks you anything your profile doesn't answer.
4. It shows you every answer. It submits only the applications you confirm, then marks them applied.

You do the logins, passwords and CAPTCHAs yourself. Some Workday sites block automated browsers; fill those in by hand.

## Add companies and searches

Everything the app reads is listed in `config.json`. To add a company, put its name and its ID on its hiring system under the matching key. The ID is in its job board's address: `"Acme": "acme"` under `greenhouse` for `boards.greenhouse.io/acme`, or under `ashby` for `jobs.ashbyhq.com/acme`. Searches for MyCareersFuture and Levels.fyi are under `mcf_searches` and `levels_searches`.

## Public site

`uv run public_site.py` builds a static copy of the jobs page in `site/`, called SG Tech & Finance jobs, for anyone to use without an account. Visitors' shortlists, statuses and notes stay in their own browser, and a job they track stays there, marked as no longer listed, after it leaves the list. Nothing personal goes into it: every job is reset to new with no notes, and your mail and added jobs stay behind. Each description is cut to a preview of a few lines.

For search engines, the build adds a description, the latest jobs as plain HTML, a page for each kind of job with at least 20 openings in Singapore (`role_pages.py`) and a `robots.txt` that welcomes search and link-preview bots and asks others to stay away (scrapers can ignore that). Set `"site_url"` in `profile.local.json` to add a sitemap and canonical address, and `"google_verification"` to the token Google Search Console gives you. It includes MyCareersFuture's and Levels.fyi's listings: the maintainer of this repo has received approval to show them. That approval doesn't cover other copies, so if you publish your own, get your own approval first or add `"mcf"` and `"levels"` to `SKIP_SOURCES` in `public_site.py`.

`uv run publish.py` builds the site and pushes it to the `gh-pages` branch, which GitHub Pages serves. To count visits with [GoatCounter](https://www.goatcounter.com/), set `"goatcounter"` in `profile.local.json` to your site code. To publish to another repo's `main` branch instead, set `"publish_repo"` in `profile.local.json` to its address. The branch is replaced each time. To publish after every scheduled fetch, add `"publish_site": true` to `profile.local.json`. Results are logged in `data/publish.log`.

GitHub can publish too: `.github/workflows/publish.yml` fetches and publishes at 8:37am Singapore time. It needs two repository secrets: `DEPLOY_KEY`, a private SSH key whose public half is a deploy key with write access on the site's repo, and `SITE_PROFILE`, JSON with `site_url`, `publish_repo` (the SSH address) and optionally `goatcounter`. Some sites give GitHub's servers less than they give a home computer, so set `"publish_site": "evening"` to have your 9pm fetch publish its fuller list over GitHub's.

## Development

Python 3.14, standard library only. Checks: `uv run pytest -q`, `uv run ruff check .` and `uv run mypy .`.
