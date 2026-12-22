import base64
import json

import pytest

import db
import mail


def job(key, company="Acme", title="Software Engineer"):
    return {"id": f"acme:{key}", "source": "acme", "company": company, "title": title, "url": "https://example.com", "location": "Singapore",
            "region": "singapore", "role": "software", "level": "mid", "posted": None, "description": "", "salary_min": None, "salary_max": None,
            "agency": 0, "team": "", "view_only": 0}


def save(jobs):
    with db.connect() as connection:
        db.save_jobs(connection, "acme", jobs)


def rows(*jobs):
    return [{"id": item["id"], "company": item["company"], "title": item["title"], "status": item.get("status", "new")} for item in jobs]


@pytest.mark.parametrize(("subject", "body", "kind"), [
    ("Thank you for applying to Acme", "We'll be in touch if there is a fit.", "applied"),
    ("Your application to Acme", "Unfortunately, we have decided not to move forward. Thank you for applying.", "rejected"),
    ("Acme: next steps", "We'd like to invite you to an interview. Please share your availability.", "interview"),
    ("Interview with Acme", "Thanks for your interest!", "interview"),
    ("Update from Acme", "Your profile was viewed.", "update"),
])
def test_kind_of(subject, body, kind):
    assert mail.kind_of(subject, body) == kind


def test_match_prefers_title_and_active_jobs():
    jobs = rows(job(1, company="The OpenAI Deployment Company", title="Forward Deployed Engineer - SGP"),
                job(2, company="OpenAI Deployment Company", title="Forward Deployed Engineer - Cybersecurity - SGP"),
                job(3, company="Grab", title="Backend Engineer"))
    found, about = mail.match_jobs("Hiring Team <no-reply@ashbyhq.com>", "Thank you for applying to The OpenAI Deployment Company", "", jobs)
    assert about and set(found) == {"acme:1", "acme:2"}
    found, _ = mail.match_jobs("no-reply@ashbyhq.com", "Your application for Forward Deployed Engineer - Cybersecurity - SGP at OpenAI Deployment Company", "", jobs)
    assert found == ["acme:2"]
    jobs[0]["status"] = "applied"
    assert mail.match_jobs("no-reply@ashbyhq.com", "Thank you for applying to OpenAI Deployment Company", "", jobs)[0] == ["acme:1"]


def test_body_match_only_for_hiring_systems():
    jobs = rows(job(1, company="Grab", title="Backend Engineer"))
    assert mail.match_jobs("News <news@example.com>", "Weekly digest", "Grab a coffee with us", jobs) == ([], False)
    assert mail.match_jobs("Grab <no-reply@greenhouse.io>", "Your application", "", jobs)[0] == ["acme:1"]


def test_suggested_status():
    assert mail.suggested_status("rejected", "applied") == "rejected"
    assert mail.suggested_status("applied", "shortlisted") == "applied"
    assert mail.suggested_status("interview", "applied") is None
    assert mail.suggested_status("applied", "rejected") is None


def test_body_text_reads_nested_parts():
    encoded = base64.urlsafe_b64encode(b"<p>Hello <b>there</b></p>").decode().rstrip("=")
    assert "Hello there" in mail.body_text({"mimeType": "multipart/alternative", "parts": [{"mimeType": "text/html", "body": {"data": encoded}}]})


def mail_row(key, **changes):
    return {"id": key, "thread_id": key, "received": "2026-12-20T04:10:11+00:00", "sender": "no-reply@ashbyhq.com", "subject": "Thank you for applying",
            "snippet": "Thanks", "kind": "applied", "job_id": None, "candidates": "[]", "state": "open"} | changes


def test_accept_and_dismiss(call):
    save([job(1), job(2)])
    with db.connect() as connection:
        db.save_mails(connection, [mail_row("m1", candidates=json.dumps(["acme:1", "acme:2"])), mail_row("m2", kind="rejected", job_id="acme:2", candidates='["acme:2"]')])
    listed = call("/api/jobs")[1]["mails"]
    assert [item["id"] for item in listed] == ["m1", "m2"] and len(listed[0]["candidates"]) == 2
    assert call("/api/mail", {"id": "m1", "action": "accept"})[0] == 400
    assert call("/api/mail", {"id": "m1", "action": "accept", "job_id": "acme:1"})[1] == {"ok": True, "status": "applied"}
    assert call("/api/mail", {"id": "m1", "action": "accept", "job_id": "acme:1"})[0] == 400
    assert call("/api/mail", {"id": "m2", "action": "dismiss"})[1] == {"ok": True}
    jobs = {item["id"]: item for item in call("/api/jobs")[1]["jobs"]}
    assert (jobs["acme:1"]["status"], jobs["acme:1"]["notes"]) == ("applied", "2026-12-20 Mail: application confirmation: Thank you for applying")
    assert jobs["acme:2"]["status"] == "new" and call("/api/jobs")[1]["mails"] == []
