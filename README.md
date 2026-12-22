# Job hunt

A local page of tech jobs in Singapore and remote, refreshed at 9am and 9pm.

## Set up on a new computer

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then clone this repo.
2. Fetch the first jobs with `uv run --no-dev fetch.py`. This takes about 2 minutes the first time.
3. Turn on the daily fetch with `uv run --no-dev schedule.py`. Add `--remove` to turn it off.
4. Copy `profile.example.json` to `profile.local.json`, then add your resume paths, pay target, answers and any companies to hide. Git ignores this file.
5. Double-click `start.command` on a Mac or `start.bat` on Windows.

Job statuses and notes are stored in `data/`, which isn't shared between computers.

## Apply

Shortlist jobs, open Claude Code in this folder and say "prepare my shortlist". Claude submits only the applications you confirm.

Companies and searches are in `config.json`.
