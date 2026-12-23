import json
import sqlite3
import subprocess
import urllib.error
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import db
import public_site
import publish
import schedule
import seed
import sources


def days_ago(days):
    return (datetime.now(UTC) - timedelta(days=days)).isoformat()


def job(key, source="acme", **changes):
    return {"id": f"{source}:{key}", "source": source, "company": "Acme", "title": "Software Engineer", "url": "https://example.com", "location": "Singapore",
            "region": "singapore", "role": "software", "level": "mid", "posted": days_ago(1), "description": "About", "salary_min": None,
            "salary_max": None, "agency": 0, "team": "", "view_only": 0} | changes


def save(source, jobs):
    with db.connect() as connection:
        db.save_jobs(connection, source, jobs)
        db.link_duplicates(connection)


def test_refetch_keeps_status_and_closes_missing_jobs(call):
    save("acme", [job(1), job(2), job(3)])
    call("/api/job", {"id": "acme:1", "status": "shortlisted", "notes": "Ask about team"})
    save("acme", [job(3)])
    jobs = {item["id"]: item for item in call("/api/jobs")[1]["jobs"]}
    assert set(jobs) == {"acme:1", "acme:3"}
    assert (jobs["acme:1"]["status"], jobs["acme:1"]["notes"], jobs["acme:1"]["closed"]) == ("shortlisted", "Ask about team", 1)


def test_mycareersfuture_duplicate_supplies_pay(call):
    save("acme", [job(1)])
    save("mcf", [job(9, "mcf", salary_min=10000, salary_max=20000)])
    jobs = call("/api/jobs")[1]["jobs"]
    assert [(item["id"], item["salary_max"], item["salary_from_mcf"]) for item in jobs] == [("acme:1", 20000, 1)]


def test_view_only_jobs_cant_change(call):
    save("acme", [job(1, "acme", company="Acme", view_only=1)])
    assert call("/api/job", {"id": "acme:1", "status": "shortlisted"})[0] == 400
    assert call("/api/jobs")[1]["jobs"][0]["status"] == "new"


def test_any_company_can_be_added(call):
    for number, company in enumerate(("GovTech", "Jane Street", "Acme")):
        assert call("/api/add", {"url": f"https://example.com/{number}", "company": company, "title": "Engineer"})[0] == 200


def test_add_matches_existing_job_or_creates_one(call):
    save("acme", [job(1)])
    assert call("/api/add", {"url": "https://linkedin.com/jobs/1", "company": "acme", "title": "Software Engineer"})[1] == {"id": "acme:1", "matched": True}
    assert call("/api/add", {"url": "https://linkedin.com/jobs/2", "company": "Other", "title": "AI Engineer"})[1]["matched"] is False
    assert call("/api/add", {"url": "javascript:alert(1)", "company": "Other", "title": "AI Engineer"})[0] == 400


@pytest.mark.parametrize("headers", [{"Origin": "https://evil.example"}, {"Host": "evil.example"}, {"Content-Type": "text/plain"}])
def test_rejects_other_sites(call, headers):
    save("acme", [job(1)])
    assert call("/api/job", {"id": "acme:1", "status": "hidden"}, headers)[0] in (400, 403)


@pytest.mark.parametrize(("value", "expected"), [
    ("December  1, 2026", "2026-12-01T00:00:00+00:00"), ("2026-12-21 06:16:39 UTC", "2026-12-21T06:16:39+00:00"), (1797552000, "2026-12-18T00:00:00+00:00"),
    ("2026-12-22T05:52:38.271959165Z", "2026-12-22T05:52:38+00:00"), ("2026-12-15T10:31:49-08:00", "2026-12-15T18:31:49+00:00"), (None, None),
])
def test_dates(value, expected):
    assert sources.iso(value) == expected


def test_mycareersfuture_skips_blocked_companies():
    item = {"uuid": "1", "title": "Software Engineer", "postedCompany": {"name": "GOVERNMENT TECHNOLOGY AGENCY"}, "hiringCompany": None,
            "salary": {"minimum": 9000, "maximum": 18000, "type": {"salaryType": "Monthly"}}, "metadata": {"newPostingDate": "2026-12-22", "jobDetailsUrl": "https://example.com"}}
    config = {"blocked": ["government technology agency"], "company_aliases": {}}
    assert sources.parse_mcf(item, config) is None
    allowed = sources.parse_mcf(item | {"postedCompany": {"name": "ACME PTE. LTD."}}, config)
    assert allowed and (allowed["salary_min"], allowed["salary_max"]) == (9000, 18000)


def test_lever_and_smartrecruiters(monkeypatch):
    lever = [{"id": "a", "text": "Senior / Software Engineer", "hostedUrl": "https://example.com/a", "createdAt": 1797552000000,
              "categories": {"location": "Singapore"}, "descriptionPlain": "Pay SGD 120,000 - 180,000", "lists": [{"text": "Skills", "content": "<li>Python</li>"}]}]
    monkeypatch.setattr(sources, "get_json", lambda url: lever)
    found = sources.lever("ShopBack", "shopback-2", {"SGD": 1.0})[0]
    assert (found["posted"], found["salary_max"], found["level"]) == ("2026-12-18T00:00:00+00:00", 15000, "senior")
    page = {"totalFound": 1, "content": [{"id": "9", "name": "Backend Engineer", "releasedDate": "2026-12-20T01:00:00.000Z", "company": {"identifier": "Grab"}}]}
    monkeypatch.setattr(sources, "get_json", lambda url: page)
    assert sources.smartrecruiters("Grab", "grab", {})[0]["url"] == "https://jobs.smartrecruiters.com/Grab/9"


def test_workable_pages_and_locations(monkeypatch):
    pages = [{"results": [{"shortcode": "A1", "title": "Backend Engineer", "published": "2026-12-20T00:00:00.000Z", "remote": False,
                           "locations": [{"city": "Singapore", "country": "Singapore"}]}], "nextPage": "next"},
             {"results": [{"shortcode": "B2", "title": "Software Engineer", "published": "2026-12-21T00:00:00.000Z", "remote": True,
                           "location": {"country": "Vietnam"}}], "nextPage": None}]
    bodies = []
    monkeypatch.setattr(sources, "get_json", lambda url, body=None: (bodies.append(dict(body or {})), pages[len(bodies) - 1])[1])
    jobs = sources.workable("Acme", "acme", {})
    assert [(job["id"], job["region"], job["url"]) for job in jobs] == [
        ("acme:A1", "singapore", "https://apply.workable.com/acme/j/A1/"), ("acme:B2", "global", "https://apply.workable.com/acme/j/B2/")]
    assert bodies[1]["token"] == "next"


def test_hacker_news_posts():
    post = {"id": 42, "created_at": "2026-12-01T16:00:00.000Z",
            "text": "Acme (YC W21) | Senior Backend Engineer | Singapore or REMOTE (APAC) | Full-time | SGD 10k-14k/month<p>We build payments infra."}
    job = sources.parse_hn(post, {"SGD": 1.0})
    assert job and (job["company"], job["title"], job["region"], job["url"]) == ("Acme", "Senior Backend Engineer", "singapore", "https://news.ycombinator.com/item?id=42")
    remote = sources.parse_hn(post | {"text": "Beta | Software Engineer | REMOTE | Full-time"}, {})
    assert remote and remote["region"] == "global"
    assert sources.parse_hn(post | {"text": "Gamma | Account Executive | Singapore"}, {}) is None
    assert sources.parse_hn(post | {"text": "Just a reply without a header"}, {}) is None


@pytest.fixture
def workday_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "WORKDAY_CACHE", tmp_path / "workday_cache.json")
    monkeypatch.setattr(sources, "WORKDAY_GAP", 0)
    monkeypatch.setattr(sources, "workday_paused", {})
    listing = {"total": 2, "jobPostings": [{"title": "Forward Deployed Engineer", "externalPath": "/job/1"}, {"title": "Account Executive", "externalPath": "/job/2"}]}
    detail = {"jobPostingInfo": {"id": "x1", "title": "Forward Deployed Engineer", "location": "2 Locations", "additionalLocations": ["Singapore"],
                                 "externalUrl": "https://example.com/1", "startDate": "2026-11-12", "jobDescription": "<p>Build</p>"}}
    calls = []

    def fake(url, body=None, limit=-1, retry_rate_limit=True):
        calls.append(url)
        return json.dumps(listing if body else detail).encode()

    monkeypatch.setattr(sources, "request", fake)
    return calls


def test_workday_reads_exact_dates(workday_calls):
    jobs = sources.workday("Salesforce", "salesforce.wd12", "Site", {"SGD": 1.0})
    assert [(item["id"], item["posted"], item["region"]) for item in jobs] == [("salesforce:x1", "2026-11-12T00:00:00+00:00", "singapore")]


def test_workday_fetches_each_job_once(workday_calls):
    first = sources.workday("Salesforce", "salesforce.wd12", "Site", {"SGD": 1.0})
    assert len(workday_calls) == 2
    assert sources.workday("Salesforce", "salesforce.wd12", "Site", {"SGD": 1.0}) == first
    assert len(workday_calls) == 3  # only the listing again, not the job details


def test_workday_rate_limit_pauses_only_that_site(workday_calls, monkeypatch):
    allowed = sources.request

    def refuse_visa(url, body=None, limit=-1, retry_rate_limit=True):
        assert retry_rate_limit is False
        if "visa" in url:
            workday_calls.append(url)
            raise urllib.error.HTTPError(url, 429, "Too Many Requests", None, None)  # type: ignore[arg-type]
        return allowed(url, body)

    monkeypatch.setattr(sources, "request", refuse_visa)
    for _ in range(2):
        with pytest.raises(sources.WorkdayBusy):
            sources.workday("Visa", "visa.wd5", "Visa", {})
    assert len(workday_calls) == 1  # the second Visa fetch didn't ask Workday again
    assert sources.workday("Salesforce", "salesforce.wd12", "Site", {"SGD": 1.0})  # other sites still load


def test_schedule_runs_twice_a_day(monkeypatch):
    monkeypatch.setattr(schedule, "SCRIPT", Path("C:/Users/O'Neil/job hunt/fetch.py"))
    command = schedule.windows_command(Path("C:/python/pythonw.exe"))
    assert "-At 9:00" in command and "-At 21:00" in command
    assert """-Argument '"C:/Users/O''Neil/job hunt/fetch.py"'""" in command.replace("\\", "/")
    assert [slot["Hour"] for slot in schedule.mac_plist(Path("/python"))["StartCalendarInterval"]] == [9, 21]


def test_status_time_is_kept_and_undo_restores_it(call):
    save("acme", [job(1)])
    status_at = lambda: call("/api/jobs")[1]["jobs"][0]["status_at"]
    assert status_at() is None
    call("/api/job", {"id": "acme:1", "status": "applied"})
    applied = status_at()
    assert applied
    call("/api/job", {"id": "acme:1", "notes": "Sent"})
    call("/api/job", {"id": "acme:1", "status": "applied"})
    assert status_at() == applied
    call("/api/job", {"id": "acme:1", "status": "rejected"})
    call("/api/job", {"id": "acme:1", "status": "applied", "status_at": applied})
    assert status_at() == applied
    assert call("/api/job", {"id": "acme:1", "status": "new", "status_at": 5})[0] == 400


def test_old_database_gets_new_columns(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as old:
        old.execute("CREATE TABLE jobs (id TEXT PRIMARY KEY, source TEXT NOT NULL, company TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL, location TEXT, region TEXT, "
                    "role TEXT, level TEXT, posted TEXT, description TEXT, salary_min INTEGER, salary_max INTEGER, agency INTEGER DEFAULT 0, team TEXT DEFAULT '', "
                    "view_only INTEGER DEFAULT 0, salary_from_mcf INTEGER DEFAULT 0, duplicate INTEGER DEFAULT 0, closed INTEGER DEFAULT 0, "
                    "status TEXT NOT NULL DEFAULT 'new', notes TEXT NOT NULL DEFAULT '', first_seen TEXT NOT NULL, last_seen TEXT NOT NULL)")
    old.close()
    with db.connect(path) as connection:
        assert "status_at" in {row[1] for row in connection.execute("PRAGMA table_info(jobs)")}


def test_levels_jobs_convert_pay_and_skip_duplicates(call):
    item = {"jobId": "abc", "title": "Backend Engineer", "company": "Acme", "locations": ["Singapore, Singapore"], "workArrangement": None,
            "postedAt": "2026-12-01T00:00:00.000Z", "baseSalaryRange": {"min": 96000, "max": 144000, "currency": "USD"}, "url": "https://www.levels.fyi/jobs?jobId=abc"}
    parsed = sources.parse_levels(item, {"blocked": [], "company_aliases": {}}, {"USD": 0.8, "SGD": 1.0})
    assert (parsed["id"], parsed["salary_min"], parsed["salary_max"], parsed["region"]) == ("levels:abc", 10000, 15000, "singapore")
    save("levels", [parsed, job(2, "levels", title="Platform Engineer")])
    save("acme", [job(1, title="Backend Engineer")])
    listed = {item["id"] for item in call("/api/jobs")[1]["jobs"]}
    assert "levels:abc" not in listed and "levels:2" in listed


def test_logos_are_served_only_when_saved(call, monkeypatch):
    import logos
    assert call("/logo?company=Acme")[0] == 400
    logos.LOGOS.mkdir()
    (logos.LOGOS / "a.png").write_bytes(b"\x89PNG" + b"0" * 400)
    logos.INDEX.write_text('{"Acme": {"checked": 1, "domain": "acme.com", "file": "a.png"}, "Beta": {"checked": 1, "domain": null}}')
    assert logos.available() == ["Acme"] and logos.logo_file("Beta") is None
    assert call("/api/jobs")[1]["logos"] == ["Acme"]
    monkeypatch.setattr(logos, "website", lambda name: "gamma.com")
    monkeypatch.setattr(logos, "icon", lambda domain: (b"x" * 500, "png"))
    save("acme", [job(1, company="Gamma")])
    assert logos.update(fixed={}) == "1 logos added, 0 companies still without one"
    assert "Gamma" in logos.available()
    monkeypatch.setattr(logos, "website", lambda name: pytest.fail("asked Levels.fyi"))
    monkeypatch.setattr(logos, "download", lambda url: (b"y" * 500, "jpg") if "mycareersfuture" in url else None)
    monkeypatch.setitem(logos.MCF_LOGOS, "Delta", "https://static.mycareersfuture.gov.sg/images/company/logos/x/delta.jpg")
    save("acme", [job(2, company="Delta")])
    assert logos.update(limit=0, fixed={}) == "1 logos added, 0 companies still without one"
    assert logos.load_index()["Delta"]["from"] == "mycareersfuture"
    assert logos.update(limit=0, fixed={"Gamma": None, "Delta": "delta.com"}) == "1 logos added, 0 companies still without one"
    assert logos.available() == ["Acme", "Delta"] and logos.load_index()["Delta"]["domain"] == "delta.com"


def test_logo_names_match_loosely():
    import logos
    assert logos.same_company("JPMorgan", "JPMorgan Chase") and logos.same_company("Standard Chartered Bank", "Standard Chartered")
    assert logos.same_company("IBM (HashiCorp)", "IBM") and logos.same_company("Acme Singapore Pte. Ltd.", "Acme")
    assert not logos.same_company("Sea", "Seagate") and not logos.same_company("Grab", "Grabango Co")


def test_old_postings_drop_out_unless_tracked(call):
    save("acme", [job(1), job(2, posted=days_ago(200)), job(3, posted=days_ago(200)), job(4, posted=None)])
    call("/api/job", {"id": "acme:3", "status": "applied"})
    listed = {item["id"] for item in call("/api/jobs")[1]["jobs"]}
    assert listed == {"acme:1", "acme:3", "acme:4"}  # acme:4 has no date, so its first-seen date counts


def test_levels_runs_at_most_once_a_day():
    import fetch
    assert not fetch.too_soon("levels", 20)
    with db.connect() as connection:
        db.save_run(connection, "levels", 5, None)
    assert fetch.too_soon("levels", 20) and not fetch.too_soon("levels", 0)


def test_public_site_leaves_out_personal_jobs(call, tmp_path):
    save("acme", [job(1), job(2), job(3, posted=days_ago(400))])
    save("mcf", [job(1, source="mcf", company="Beta")])
    save("levels", [job(1, source="levels", company="Gamma")])
    call("/api/job", {"id": "acme:1", "status": "applied", "notes": "Interview on Friday"})
    call("/api/add", {"url": "https://example.com/mine", "company": "Mine", "title": "Engineer"})
    data = public_site.build(tmp_path / "site")
    assert sorted(found["id"] for found in data["jobs"]) == ["acme:1", "acme:2", "levels:1", "mcf:1"]
    assert {(found["status"], found["notes"]) for found in data["jobs"]} == {("new", "")}
    assert all("description" not in found for found in data["jobs"])
    written = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    assert "window.PUBLIC = true" in written and "SG Tech &amp; Finance jobs" in written and "Interview on Friday" not in (tmp_path / "site" / "jobs.json").read_text()


@pytest.mark.parametrize(("separate", "branch"), [(False, "gh-pages"), (True, "main")])
def test_publish_keeps_one_anonymous_commit(tmp_path, monkeypatch, separate, branch):
    origin, repo = tmp_path / "origin.git", tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "--bare", origin], check=True)
    subprocess.run(["git", "init", "-q", repo], check=True)
    for args in (["remote", "add", "origin", str(origin)], ["config", "user.name", "Test"], ["config", "user.email", "test@example.com"]):
        subprocess.run(["git", "-C", repo, *args], check=True)
    monkeypatch.setattr(publish, "ROOT", repo)
    monkeypatch.setattr(publish, "load_profile", lambda: {"publish_repo": str(origin)} if separate else {})  # never your real one
    save("acme", [job(1)])
    publish.publish()
    publish.publish()

    def on_branch(*args):
        return subprocess.run(["git", "-C", origin, *args], capture_output=True, text=True, check=True).stdout.split()

    assert on_branch("rev-list", "--count", branch) == ["1"]
    assert on_branch("log", "--format=%ae %ce", branch) == ["publisher@site.invalid", "publisher@site.invalid"]
    assert {".nojekyll", "index.html", "jobs.json"} <= set(on_branch("ls-tree", "--name-only", branch))


def test_public_site_publishes_only_a_preview_of_each_description():
    text = "About Acme\nWe are great.\nAbout the role\n" + "Build things with customers. " * 40
    save("acme", [job(1, description=text), job(2, description="")])
    found = {item["id"]: item for item in public_site.export()["jobs"]}
    shown = found["acme:1"]["preview"]
    assert shown.startswith("Build things") and shown.endswith("…") and len(shown) <= public_site.PREVIEW_LENGTH
    assert public_site.preview(shown) == shown  # unchanged when a run on GitHub publishes it again
    assert "preview" not in found["acme:2"]


def test_seed_restores_what_the_site_listed(tmp_path, monkeypatch):
    import fetch

    save("acme", [job(1, posted=None)])
    save("levels", [job(1, source="levels", company="Gamma")])
    with db.connect() as connection:
        db.save_run(connection, "levels", 1, None)
    before = public_site.export()
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "fresh" / "jobs.db")
    assert seed.seed(before) == 2
    after = public_site.export()
    by_id = lambda data: sorted(data["jobs"], key=lambda found: found["id"])
    assert by_id(after) == by_id(before) and after["runs"] == before["runs"]
    assert fetch.too_soon("levels", 20)
    with pytest.raises(ValueError, match="only fills an empty one"):
        seed.seed(before)


def test_public_site_counts_visits_only_when_set_up(monkeypatch):
    monkeypatch.setattr(public_site, "load_profile", dict)
    assert "goatcounter" not in public_site.page()
    monkeypatch.setattr(public_site, "load_profile", lambda: {"goatcounter": "example"})
    assert 'data-goatcounter="https://example.goatcounter.com/count"' in public_site.page()


def test_github_run_keeps_levels_jobs_it_did_not_see():
    save("levels", [job(1, source="levels", company="Gamma")])
    save("levels", [job(2, source="levels", company="Delta")])  # a partial result, which closes job 1
    seed.keep_levels()
    assert sorted(found["id"] for found in public_site.export()["jobs"]) == ["levels:1", "levels:2"]


@pytest.mark.parametrize(("setting", "hour", "publishes"), [(True, 9, True), ("evening", 9, False), ("evening", 21, True), ("evening", 7, True), (None, 21, False)])
def test_publish_setting(setting, hour, publishes):
    import fetch

    assert fetch.publishes_now(setting, hour) is publishes


def test_public_site_helps_search_engines_without_trusting_listings(tmp_path, monkeypatch):
    monkeypatch.setattr(public_site, "load_profile", lambda: {"site_url": "https://example.github.io/", "google_verification": "abc123"})
    save("acme", [job(1, title='<img src=x onerror="alert(1)"> Engineer'), job(2, title="Engineer in Spain", region="restricted")])
    public_site.build(tmp_path / "site")

    def written(name):
        return (tmp_path / "site" / name).read_text(encoding="utf-8")

    assert "<img src=x" not in written("index.html") and "&lt;img src=x onerror=" in written("index.html")
    assert "Engineer in Spain" not in written("index.html")  # the list is headed Singapore
    for tag in ('<link rel="canonical" href="https://example.github.io/">', 'content="abc123"', "Content-Security-Policy", 'name="description"'):
        assert tag in written("index.html")
    assert "User-agent: Googlebot" in written("robots.txt") and "User-agent: *\nDisallow: /" in written("robots.txt")
    assert "Sitemap: https://example.github.io/sitemap.xml" in written("robots.txt")
    assert "<loc>https://example.github.io/</loc>" in written("sitemap.xml")


def test_public_site_has_a_page_for_each_kind_of_job_with_enough_openings(tmp_path, monkeypatch):
    monkeypatch.setattr(public_site, "load_profile", lambda: {"site_url": "https://example.github.io"})
    monkeypatch.setattr(public_site.role_pages, "MIN_JOBS", 2)
    paid = {"salary_min": 5000, "salary_max": 7000}
    save("acme", [job(1, title="<b>Bold</b> Engineer", **paid), job(2), job(3, role="tax"), job(4, title="Engineer in Spain", region="restricted")])
    public_site.build(tmp_path / "site")

    def written(name):
        return (tmp_path / "site" / name).read_text(encoding="utf-8")

    page = written("software-engineer-jobs-singapore/index.html")
    assert "<b>Bold" not in page and "&lt;b&gt;Bold" in page and "Engineer in Spain" not in page
    assert "S$5,000 to S$7,000 a month" in page and "2 open roles from 1 employers" in page
    assert '<link rel="canonical" href="https://example.github.io/software-engineer-jobs-singapore/">' in page
    assert not (tmp_path / "site" / "tax-jobs-singapore").exists()  # one opening is too few
    assert 'href="software-engineer-jobs-singapore/"' in written("index.html") and 'href="favicon.svg"' in written("index.html")
    assert "https://example.github.io/software-engineer-jobs-singapore/</loc>" in written("sitemap.xml")
    assert written("favicon.svg").startswith("<svg ")
