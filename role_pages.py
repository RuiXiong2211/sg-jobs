"""Static pages for the public site, one per kind of job, so a search such as "accounting jobs singapore" has a page to land on.

Each is plain HTML with no script of its own: how many are open, the pay, who is hiring and the latest listings.
Titles and companies come from other sites, so all of them are escaped.
"""
import html
import statistics
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

MIN_JOBS = 20  # fewer than this makes a thin page, which search engines mark down
LISTED = 100
SINGAPORE = timezone(timedelta(hours=8))
PAGES = [  # (folder, heading, field of a job, the value it needs)
    ("software-engineer-jobs-singapore", "Software engineer jobs", "role", "software"),
    ("ai-machine-learning-jobs-singapore", "AI and machine learning jobs", "role", "ai"),
    ("forward-deployed-engineer-jobs-singapore", "Forward deployed engineer jobs", "role", "fde"),
    ("solutions-architect-jobs-singapore", "Solutions architect jobs", "role", "architect"),
    ("accounting-jobs-singapore", "Accounting jobs", "role", "accounting"),
    ("audit-risk-compliance-jobs-singapore", "Audit, risk and compliance jobs", "role", "risk"),
    ("tax-jobs-singapore", "Tax jobs", "role", "tax"),
    ("treasury-jobs-singapore", "Treasury jobs", "role", "treasury"),
    ("fpa-jobs-singapore", "FP&A and business finance jobs", "role", "fpa"),
    ("finance-manager-jobs-singapore", "Finance manager jobs", "role", "general"),
    ("investment-banking-jobs-singapore", "Investment and banking jobs", "role", "investment"),
    ("internships-graduate-jobs-singapore", "Internships and graduate jobs", "level", "junior"),
]
STYLE = """:root { color-scheme:light dark; --ink:light-dark(#14201b,#e6ece9); --soft:light-dark(#56655e,#9fb0a8); --accent:light-dark(#047857,#34d399); }
body { max-width:760px; margin:0 auto; padding:24px 20px 48px; font:15px/1.5 system-ui,sans-serif; color:var(--ink); background:light-dark(#fff,#101513); }
a { color:var(--accent); } h1 { font-size:26px; line-height:1.25; } h2 { font-size:17px; margin-top:32px; }
ul { padding:0; list-style:none; } .jobs li { padding:10px 0; border-bottom:1px solid light-dark(#e3e9e6,#27302c); }
.jobs span { display:block; color:var(--soft); font-size:13px; }"""


def money(value: float) -> str:
    return f"S${value:,.0f}"


def pay(job: dict[str, Any]) -> str:
    low, high = job["salary_min"], job["salary_max"]
    if not high:
        return ""
    return f"{money(low)} to {money(high)} a month" if low and low != high else f"{money(high)} a month"


def when(job: dict[str, Any]) -> str:
    return job["posted"] or job["first_seen"]


def day(moment: datetime) -> str:
    return f"{moment.day} {moment:%b %Y}"


def facts(rows: list[dict[str, Any]], with_median: bool) -> str:
    text = f"{len(rows):,} open roles from {len({job['company'] for job in rows}):,} employers."
    # The same median the app shows: of the midpoints of the stated ranges.
    paid = [((job["salary_min"] or job["salary_max"]) + job["salary_max"]) / 2 for job in rows if job["salary_max"]]
    if with_median and len(paid) >= 10:
        text += f" Median pay is {money(statistics.median(paid))} a month, from the {len(paid):,} listings that state it."
    return text


def render(heading: str, folder: str, about: str, rows: list[dict[str, Any]], others: list[tuple[str, str]], site: str, counter: str,
           counter_script: str) -> str:
    e = html.escape
    title = f"{heading} in Singapore ({len(rows):,} open) | SG Tech Jobs"
    summary = f"{heading} in Singapore: {about}"
    count_host = f" https://{counter}.goatcounter.com" if counter else " 'none'"
    script_host = " https://gc.zgo.at" if counter else " 'none'"
    policy = (f"default-src 'none'; style-src 'unsafe-inline'; img-src 'self'{count_host if counter else ''}; script-src{script_host}; "
              f"connect-src{count_host}; base-uri 'none'; form-action 'none'")
    canonical = f'<link rel="canonical" href="{e(site)}/{folder}/">\n<meta property="og:url" content="{e(site)}/{folder}/">\n' if site else ""
    hiring = Counter(job["company"] for job in rows if not job["agency"]).most_common(8)
    hiring_line = f"<p>Hiring most: {e(', '.join(f'{company} ({n})' for company, n in hiring))}.</p>\n" if hiring else ""
    items = "".join(
        f'<li><a href="{e(job["url"])}" target="_blank" rel="noopener noreferrer">{e(job["title"])}</a>'
        f'<span>{e(" · ".join(filter(None, [job["company"], pay(job), "posted " + day(datetime.fromisoformat(when(job)).astimezone(SINGAPORE))])))}</span></li>\n'
        for job in rows[:LISTED])
    links = "".join(f'<li><a href="../{other}/">{e(name)} in Singapore</a></li>\n' for other, name in others)
    tag = f'<script data-goatcounter="https://{counter}.goatcounter.com/count" async {counter_script}></script>\n' if counter else ""
    return (f'<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta http-equiv="Content-Security-Policy" content="{policy}">\n'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">\n<meta name="referrer" content="strict-origin-when-cross-origin">\n'
            f'<title>{e(title)}</title>\n<meta name="description" content="{e(summary)}">\n<meta property="og:type" content="website">\n'
            f'<meta property="og:title" content="{e(title)}">\n<meta property="og:description" content="{e(summary)}">\n{canonical}'
            f'<link rel="icon" type="image/svg+xml" href="../favicon.svg">\n<style>\n{STYLE}\n</style>\n</head>\n<body>\n<main>\n'
            f'<p><a href="../">SG Tech &amp; Finance jobs</a></p>\n<h1>{e(heading)} in Singapore</h1>\n'
            f'<p>{e(about)} Updated {day(datetime.now(SINGAPORE))}.</p>\n{hiring_line}'
            f'<p><a href="../">Search every job, filter by pay and keep a shortlist</a></p>\n'
            f'<h2>Latest {len(rows[:LISTED])} openings</h2>\n<ul class="jobs">\n{items}</ul>\n'
            f'<nav><h2>Other searches</h2>\n<ul>\n{links}</ul></nav>\n</main>\n{tag}</body>\n</html>\n')


def build(out: Path, jobs: list[dict[str, Any]], site: str, counter: str, counter_script: str) -> list[tuple[str, str]]:
    """Write a page for each kind with enough Singapore jobs and return their (folder, heading)."""
    listed = sorted((job for job in jobs if job["region"] == "singapore" and job["url"].startswith(("https://", "http://"))), key=when, reverse=True)
    groups = [(folder, heading, field, [job for job in listed if job[field] == value]) for folder, heading, field, value in PAGES]
    groups = [group for group in groups if len(group[3]) >= MIN_JOBS]
    made = [(folder, heading) for folder, heading, _, _ in groups]
    for folder, heading, field, rows in groups:
        (out / folder).mkdir(parents=True, exist_ok=True)
        others = [page for page in made if page[0] != folder]
        about = facts(rows, with_median=field == "role")  # a few employers' very high ranges would make an interns' median misleading
        (out / folder / "index.html").write_text(render(heading, folder, about, rows, others, site, counter, counter_script), encoding="utf-8")
    return made
