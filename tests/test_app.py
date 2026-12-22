import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import db
import schedule
import server
import sources


def job(key, source="acme", **changes):
    return {"id": f"{source}:{key}", "source": source, "company": "Acme", "title": "Software Engineer", "url": "https://example.com", "location": "Singapore",
            "region": "singapore", "role": "software", "level": "mid", "posted": "2026-12-01T00:00:00+00:00", "description": "About", "salary_min": None,
            "salary_max": None, "agency": 0, "team": "", "view_only": 0} | changes


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "jobs.db")


@pytest.fixture
def call(monkeypatch):
    httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    host = f"127.0.0.1:{httpd.server_port}"
    monkeypatch.setattr(server, "HOSTS", {host})
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def send(path, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(f"http://{host}{path}", data=data, headers={"Content-Type": "application/json"} | (headers or {}))
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    yield send
    httpd.shutdown()
    httpd.server_close()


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


def test_govtech_is_view_only(call):
    save("govtech", [job(1, "govtech", company="GovTech", view_only=1)])
    assert call("/api/job", {"id": "govtech:1", "status": "shortlisted"})[0] == 400
    assert call("/api/add", {"url": "https://example.com/1", "company": "GovTech", "title": "Engineer"})[0] == 400
    assert call("/api/jobs")[1]["jobs"][0]["status"] == "new"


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


def test_workday_reads_exact_dates(monkeypatch):
    listing = {"total": 2, "jobPostings": [{"title": "Forward Deployed Engineer", "externalPath": "/job/1"}, {"title": "Account Executive", "externalPath": "/job/2"}]}
    detail = {"jobPostingInfo": {"id": "x1", "title": "Forward Deployed Engineer", "location": "2 Locations", "additionalLocations": ["Singapore"],
                                 "externalUrl": "https://example.com/1", "startDate": "2026-11-12", "jobDescription": "<p>Build</p>"}}
    monkeypatch.setattr(sources, "get_json", lambda url, body=None: listing if body else detail)
    jobs = sources.workday("Salesforce", "salesforce.wd12", "Site", {"SGD": 1.0})
    assert [(item["id"], item["posted"], item["region"]) for item in jobs] == [("salesforce:x1", "2026-11-12T00:00:00+00:00", "singapore")]


def test_schedule_runs_twice_a_day(monkeypatch):
    monkeypatch.setattr(schedule, "SCRIPT", Path("C:/Users/O'Neil/job hunt/fetch.py"))
    command = schedule.windows_command(Path("C:/python/pythonw.exe"))
    assert "-At 9:00" in command and "-At 21:00" in command
    assert """-Argument '"C:/Users/O''Neil/job hunt/fetch.py"'""" in command.replace("\\", "/")
    assert [slot["Hour"] for slot in schedule.mac_plist(Path("/python"))["StartCalendarInterval"]] == [9, 21]
