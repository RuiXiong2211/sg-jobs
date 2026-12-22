# SG tech jobs

A local page of tech jobs in Singapore and remote, refreshed at 9am and 9pm.

![Searching for forward deployed roles, sorted by pay](docs/demo.gif)

**Watch with sound (46 seconds, narrated, example data):**

https://github.com/user-attachments/assets/f71b292f-f7dc-40ea-91be-fcd92fde534c

## What it does

- **Reads jobs from the source.** It reads companies' own hiring systems (Greenhouse, Ashby, Lever, SmartRecruiters, Workable, Workday and others), MyCareersFuture, Hacker News' monthly "Who is hiring?" thread and Levels.fyi's job search (through its public MCP server), then keeps the tech roles in Singapore, remote, or open to APAC.
- **Filters and sorting.** Search, pay, location, role, level and posting-date filters in a sidebar, with any you change shown as chips. Sort by newest or highest pay. Every job links to the company's pay data on Levels.fyi.
- **Company logos.** Each fetch looks up a few more company websites through Levels.fyi and saves their icons in `assets/logos/`, which is committed so a fresh copy has them. Run `uv run logos.py 100` to fetch more at once. The logos belong to their companies and are shown only to identify them.
- **Tracks your applications.** Shortlist jobs, keep notes, and track them under **My applications**. With Gmail connected, emails about your applications are suggested as status updates.
- **Lists the sites it can't read.** The **Other job sites** tab links to sites whose rules don't allow automated reading, such as LinkedIn and Careers@Gov, so you can check them yourself. Add any job you find there with **Add a job link**.

## Set up on a new computer

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then clone this repo.
2. Fetch the first jobs with `uv run --no-dev fetch.py`. This takes about 2 minutes the first time.
3. Turn on the daily fetch with `uv run --no-dev schedule.py`. Add `--remove` to turn it off.
4. Copy `profile.example.json` to `profile.local.json`, then add your resume paths, pay target, answers and any companies to hide. Git ignores this file.
5. Double-click `start.command` on a Mac or `start.bat` on Windows.

Job statuses and notes are stored in `data/`, which isn't shared between computers.

## Connect Gmail (optional)

Each fetch also reads the last 30 days of Gmail for emails about your applications: confirmations, rejections, interview invites and offers. They show under **My applications** with a suggested change, such as "Mark rejected and add note". Nothing changes until you click. The app asks Google for read-only access, so it can't send, delete or label mail.

Set it up once:

1. In [Google Cloud console](https://console.cloud.google.com/), create a project, then enable the **Gmail API** under *APIs & Services → Library*.
2. Open *Google Auth Platform*, choose **Get started**, name the app (say, sg-tech-jobs), choose **External**, and enter your email.
3. Under *Audience*, choose **Publish app**. If it stays in Testing, Google signs you out every 7 days.
4. Under *Clients*, create a **Desktop app** client, download its JSON file and save it as `data/google_client.json`.
5. Run `uv run mail.py --connect` and sign in. Google warns that the app isn't verified, because you made it yourself. Choose *Advanced → Go to sg-tech-jobs*.

To check mail now, run `uv run mail.py`. To disconnect, run `uv run mail.py --disconnect`, then remove the app at [Google account permissions](https://myaccount.google.com/permissions). The sign-in token is kept in `data/`, which Git ignores.

## Apply

Shortlist jobs, open Claude Code in this folder and say "prepare my shortlist". Claude submits only the applications you confirm.

Companies and searches are in `config.json`.
