"""Builds the public site, SG Tech & Finance jobs: a static folder from this app's page and its current listings.

Usage: uv run public_site.py [out dir, default site]. Serve the folder with any static host.

Nothing personal goes out: every job is reset to "new" with no notes, and mail and the owner's own added jobs stay
behind. Of each description only the first few lines go out, as a preview. Levels.fyi's and MyCareersFuture's listings are included; the maintainer has approval to show
them. Visitors' shortlists and notes live in their own browser (public/shim.js).
"""
import json
import re
import shutil
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import db
import logos
import server
from settings import load_profile

ROOT = Path(__file__).parent
PUBLIC_FIELDS = ("id", "source", "company", "title", "url", "location", "region", "role", "level", "posted", "salary_min", "salary_max",
                 "agency", "team", "salary_from_mcf", "first_seen")
SKIP_SOURCES = {"manual"}
PREVIEW_LENGTH = 320
ROLE_HEADING = re.compile(r"^(?:about the (?:role|job|position|opportunity)|the role|the opportunity|role overview|job description|"
                          r"what you(?:['’]ll| will) (?:do|be doing)|(?:key |job )?responsibilities)[ \t]*[:?]?[ \t]*$", re.IGNORECASE | re.MULTILINE)
SWAPS = [  # (text in index.html, text on the public site)
    ('src: "/logo?company=" + encodeURIComponent(name)', 'src: "logos/" + data.logo_files[name]'),
    ("if (!data.gmail) nodes.push(gmailHelp());", "if (!data.gmail && !window.PUBLIC) nodes.push(gmailHelp());"),
    (("To apply, open Claude Code in this app's folder and say “prepare my shortlist”. You see every answer first, and nothing is submitted until you confirm. "
      "It needs the Claude in Chrome extension, and you do the logins and CAPTCHAs yourself."),
     "Your shortlist, statuses and notes are saved in this browser only. No account needed."),
    ("Jobs are fetched at 9am and 9pm while the schedule is on, or any time with Fetch now.", "Jobs are refreshed twice a day."),
    ("<title>SG tech jobs</title>", "<title>SG Tech &amp; Finance jobs</title>"),
    ('stroke-width="2.5"/></svg>SG tech jobs</h1>', 'stroke-width="2.5"/></svg>SG Tech &amp; Finance jobs</h1>'),
    ("Can't reach the app. Start it again, then reload this page.", "Couldn't load the jobs. Check your connection, then reload this page."),
    ("No description saved for this job. Open the posting to read it.", "Read the full description on the employer's site."),
    ("The list is in manual_sites in config.json.", "Each link opens the site in a new tab."),
    ("Click Fetch now at the top to get them. The first fetch takes a few minutes.", "The list is being updated. Check back in a few minutes."),
]


def preview(description: str) -> str:
    """The first lines of a description, from its "About the role" heading if it has one, since many open with the same company blurb."""
    found = ROLE_HEADING.search(description)
    text = " ".join(description[found.end() if found else 0:].split()) or " ".join(description.split())
    if len(text) <= PREVIEW_LENGTH:
        return text
    return text[:PREVIEW_LENGTH - 1].rsplit(" ", 1)[0].rstrip(" ,;:.") + "…"


def export() -> dict[str, Any]:
    listed = server.list_jobs()
    # The age cutoff again, without the app's exception for tracked jobs, so nothing hints at what the owner tracks.
    cutoff = (datetime.now(UTC) - timedelta(days=server.load_config().get("max_age_days", 182))).isoformat()
    jobs = [{key: job[key] for key in PUBLIC_FIELDS} | {"status": "new", "notes": "", "status_at": None, "view_only": 0, "closed": 0}
            for job in listed["jobs"] if job["source"] not in SKIP_SOURCES and not job["view_only"] and not job["closed"]
            and (job["posted"] or job["first_seen"]) >= cutoff]
    with db.connect() as connection:
        texts = {row["id"]: row["description"] for row in connection.execute("SELECT id, description FROM jobs WHERE description != ''")}
    for job in jobs:
        if job["id"] in texts:
            job["preview"] = preview(texts[job["id"]])
    companies = {job["company"] for job in jobs}
    files = {name: entry["file"] for name, entry in logos.load_index().items() if entry.get("file") and name in companies}
    runs = [{"source": run["source"], "at": run["at"], "count": run["count"], "error": None} for run in listed["runs"] if run["source"] not in SKIP_SOURCES | {"gmail"}]
    return {"jobs": jobs, "runs": runs, "tracked": listed["tracked"], "pay_target": 3000, "logo_files": files, "manual_sites": listed["manual_sites"]}


def page() -> str:
    text = (ROOT / "index.html").read_text(encoding="utf-8")
    shim = (ROOT / "public" / "shim.js").read_text(encoding="utf-8")
    text = text.replace("<script>", "<script>\n" + shim + "\n", 1).replace("</style>", "#fetch { display:none; }\n</style>", 1)
    for old, new in SWAPS:
        if old not in text:
            raise ValueError(f"index.html changed, update SWAPS: {old[:60]}")
        text = text.replace(old, new)
    if counter := load_profile().get("goatcounter"):  # your GoatCounter site code, kept in your profile so this code doesn't name it
        tag = f'<script data-goatcounter="https://{counter}.goatcounter.com/count" async src="https://gc.zgo.at/count.js"></script>'
        text = text.replace("</body>", tag + "\n</body>", 1)
    return text


def build(out: Path) -> dict[str, Any]:
    data = export()
    shutil.rmtree(out, ignore_errors=True)
    (out / "logos").mkdir(parents=True)
    (out / "jobs.json").write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    for file in set(data["logo_files"].values()):
        shutil.copy(logos.LOGOS / file, out / "logos" / file)
    (out / "index.html").write_text(page(), encoding="utf-8")
    return data


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "site"
    data = build(out)
    print(f"{len(data['jobs'])} jobs and {len(data['logo_files'])} logos in {out}")
