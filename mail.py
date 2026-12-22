"""Read-only Gmail check: finds emails about your applications and suggests status changes.

Connect once with `uv run mail.py --connect`. After that, every fetch also checks mail.
"""
import base64
import hashlib
import html
import json
import re
import secrets
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import db
from sources import plain

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
LOOKBACK_DAYS = 30
MAX_NEW = 150
HIRING_SENDERS = ("greenhouse.io", "greenhouse-mail.io", "ashbyhq.com", "lever.co", "myworkday.com", "workday.com", "smartrecruiters.com", "eightfold.ai",
                  "recruitee.com", "icims.com", "taleo.net", "successfactors.com", "workablemail.com", "breezy.hr", "jobvite.com", "teamtailor.com")
NOT_APPLICATIONS = ("linkedin.com", "glassdoor.com", "mycareersfuture.gov.sg", "jobstreet.com", "indeed.com", "hellointerview.com")
QUERY = (f"newer_than:{LOOKBACK_DAYS}d -in:sent -in:chats -category:promotions -category:social "
         + " ".join(f"-from:{domain}" for domain in NOT_APPLICATIONS)
         + " {" + " ".join(f"from:{domain}" for domain in HIRING_SENDERS)
         + " subject:application subject:applying subject:applied subject:interview subject:candidacy subject:candidate subject:offer}")
KINDS = {
    "rejected": re.compile(r"unfortunately|not (to )?(be )?mov(e|ing) forward|decided to (move|proceed|pursue|go)\b.{0,40}\bother|other candidates|"
                           r"not been selected|no longer (being )?consider|regret to", re.IGNORECASE),
    "offer": re.compile(r"\boffer (letter|of employment)|pleased to offer|extend (you )?an offer", re.IGNORECASE),
    "interview": re.compile(r"invit\w* you to (an? )?(interview|chat|call)|schedul\w* (an? |your )?(interview|call|chat|time)|your availability|book a time|"
                            r"phone screen|interview (invitation|request|with)|coding (challenge|test|assessment)|take[- ]home|hackerrank|codesignal", re.IGNORECASE),
    "applied": re.compile(r"thank(s| you) for (applying|your application|submitting)|application (has been |was )?received|received your application|"
                          r"we('ve| have) received|application (submitted|confirmation)|thank(s| you) for your interest", re.IGNORECASE),
}
NOTE = {"rejected": "rejection", "offer": "offer", "interview": "interview or next step", "applied": "application confirmation", "update": "update"}
ACTIVE = ("shortlisted", "ready", "applied")
COMPANY_FILLER = {"the", "pte", "ltd", "inc", "llc", "limited", "corp", "corporation", "co", "singapore", "sg", "group", "holdings"}


class MailError(Exception):
    pass


def client_path() -> Path:
    return db.DB_PATH.parent / "google_client.json"


def token_path() -> Path:
    return db.DB_PATH.parent / "gmail_token.json"


def connected() -> bool:
    return token_path().exists()


def post_form(url: str, fields: dict[str, str]) -> dict[str, Any]:
    request = urllib.request.Request(url, data=urllib.parse.urlencode(fields).encode())
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        detail = json.loads(error.read() or b"{}")
        if detail.get("error") == "invalid_grant":
            raise MailError("Gmail sign-in expired or was removed. Run `uv run mail.py --connect` again.") from error
        raise MailError(f"Google refused the sign-in: {detail.get('error_description') or detail.get('error') or error.code}") from error


def client() -> dict[str, str]:
    if not client_path().exists():
        raise MailError(f"Save your Google OAuth client file as {client_path()} first. See README.md.")
    data = json.loads(client_path().read_text(encoding="utf-8"))
    return data.get("installed") or data.get("web") or data


def connect() -> None:
    settings = client()
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state, result = secrets.token_urlsafe(16), {}

    class Callback(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            if query.get("state", [""])[0] == state:
                result.update({key: values[0] for key, values in query.items()})
            body = ("Gmail is connected. You can close this tab." if "code" in result else "Gmail wasn't connected. Go back to the terminal.").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    callback = HTTPServer(("127.0.0.1", 0), Callback)
    callback.timeout = 5
    redirect = f"http://127.0.0.1:{callback.server_port}"
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": settings["client_id"], "redirect_uri": redirect, "response_type": "code", "scope": SCOPE, "access_type": "offline",
        "prompt": "consent", "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})
    print(f"Sign in to Google in your browser. If it doesn't open, go to:\n{url}\n", flush=True)
    webbrowser.open(url)
    deadline = time.monotonic() + 300
    while not result and time.monotonic() < deadline:
        callback.handle_request()
    callback.server_close()
    if "code" not in result:
        raise MailError(f"Not connected: {result.get('error', 'no answer from Google within 5 minutes')}")
    tokens = post_form(TOKEN_URL, {"code": result["code"], "client_id": settings["client_id"], "client_secret": settings.get("client_secret", ""),
                                   "redirect_uri": redirect, "grant_type": "authorization_code", "code_verifier": verifier})
    if SCOPE not in tokens.get("scope", "").split() or "refresh_token" not in tokens:
        raise MailError("Google didn't grant read-only Gmail access. Run `uv run mail.py --connect` again and allow it.")
    token_path().parent.mkdir(exist_ok=True)
    token_path().write_text(json.dumps({"refresh_token": tokens["refresh_token"]}), encoding="utf-8")


def access_token() -> str:
    settings = client()
    refresh = json.loads(token_path().read_text(encoding="utf-8"))["refresh_token"]
    return post_form(TOKEN_URL, {"client_id": settings["client_id"], "client_secret": settings.get("client_secret", ""),
                                 "refresh_token": refresh, "grant_type": "refresh_token"})["access_token"]


def gmail(token: str, path: str, params: dict[str, str] | None = None) -> Any:
    url = f"{API}/{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        raise MailError(f"Gmail returned HTTP {error.code}") from error


def message_ids(token: str) -> list[str]:
    ids: list[str] = []
    page: dict[str, str] = {"q": QUERY, "maxResults": "100"}
    while len(ids) < 500:
        result = gmail(token, "messages", page)
        ids += [item["id"] for item in result.get("messages", [])]
        if not result.get("nextPageToken"):
            break
        page["pageToken"] = result["nextPageToken"]
    return ids


def decode(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")


def body_text(payload: dict) -> str:
    found: dict[str, str] = {}

    def walk(part: dict) -> None:
        kind, data = part.get("mimeType", ""), part.get("body", {}).get("data")
        if data and kind in ("text/plain", "text/html") and kind not in found:
            found[kind] = decode(data)
        for child in part.get("parts", []):
            walk(child)

    walk(payload)
    return found.get("text/plain") or plain(found.get("text/html", ""))


def normal(text: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", text.lower()).strip() + " "


def company_key(name: str) -> str:
    return " ".join(word for word in normal(re.sub(r"\(.*?\)", " ", name)).split() if word not in COMPANY_FILLER)


def kind_of(subject: str, body: str) -> str:
    for text in (subject, body[:3000]):
        for kind, pattern in KINDS.items():
            if pattern.search(text):
                return kind
    return "update"


def from_hiring_system(sender: str) -> bool:
    address = sender.lower().rsplit("<", 1)[-1]
    return any(domain in address for domain in HIRING_SENDERS)


def match_jobs(sender: str, subject: str, body: str, jobs: list[sqlite3.Row]) -> tuple[list[str], bool]:
    """Returns candidate job ids and whether the email is about a known company at all."""
    by_company: dict[str, list[sqlite3.Row]] = {}
    for row in jobs:
        key = company_key(row["company"])
        if len(key) >= 3:
            by_company.setdefault(key, []).append(row)
    header, text = normal(f"{sender} {subject}"), normal(body[:1500])
    hits = [key for key in by_company if f" {key} " in header]
    if not hits and from_hiring_system(sender):
        hits = [key for key in by_company if f" {key} " in text]
    if not hits:
        return [], False
    active = [key for key in hits if any(row["status"] in ACTIVE for row in by_company[key])]
    rows = [row for key in (active or hits) for row in by_company[key]]
    titled = [row for row in rows if len(normal(row["title"])) > 6 and normal(row["title"]) in header + text]
    rows = titled or [row for row in rows if row["status"] in ACTIVE] or rows
    return [row["id"] for row in rows[:30]], True


def suggested_status(kind: str, status: str) -> str | None:
    if kind == "rejected":
        return None if status == "rejected" else "rejected"
    if kind in ("applied", "interview", "offer") and status in ("new", "shortlisted", "ready"):
        return "applied"
    return None


def read(token: str, message_id: str, jobs: list[sqlite3.Row]) -> dict[str, Any]:
    message = gmail(token, f"messages/{message_id}", {"format": "full"})
    headers = {header["name"].lower(): header["value"] for header in message["payload"].get("headers", [])}
    sender, subject, body = headers.get("from", ""), headers.get("subject", "(no subject)"), body_text(message["payload"])
    candidates, about_company = match_jobs(sender, subject, body, jobs)
    kind = kind_of(subject, body)
    statuses = {row["id"]: row["status"] for row in jobs}
    state = "open" if about_company or from_hiring_system(sender) else "ignored"
    if len(candidates) == 1 and state == "open" and kind == "applied" and suggested_status(kind, statuses[candidates[0]]) is None:
        state = "done"
    received = datetime.fromtimestamp(int(message["internalDate"]) / 1000, UTC).isoformat(timespec="seconds")
    return {"id": message_id, "thread_id": message["threadId"], "received": received, "sender": sender[:300], "subject": subject[:300],
            "snippet": html.unescape(message.get("snippet", ""))[:400], "kind": kind, "job_id": candidates[0] if len(candidates) == 1 else None,
            "candidates": json.dumps(candidates), "state": state}


def check_mail() -> int:
    token = access_token()
    ids = message_ids(token)
    with db.connect() as connection:
        known = {row[0] for row in connection.execute("SELECT id FROM mails")}
        jobs = connection.execute("SELECT id, company, title, status FROM jobs WHERE view_only=0").fetchall()
    found = [read(token, message_id, jobs) for message_id in [item for item in ids if item not in known][:MAX_NEW]]
    with db.connect() as connection:
        db.save_mails(connection, found)
        return connection.execute("SELECT count(*) FROM mails WHERE state='open'").fetchone()[0]


def check_and_record() -> str | None:
    """Checks mail if Gmail is connected and records the run. Returns a log line, or None when not connected."""
    if not connected():
        return None
    try:
        count, error = check_mail(), None
        message = f"{count} job emails waiting"
    except Exception as failure:  # noqa: BLE001
        count, error = None, f"{type(failure).__name__}: {failure}"[:300]
        message = error
    with db.connect() as connection:
        db.save_run(connection, "gmail", count, error)
    return message


def main() -> None:
    try:
        if "--connect" in sys.argv:
            connect()
            print("Gmail is connected with read-only access. Checking mail now…", flush=True)
        elif "--disconnect" in sys.argv:
            token_path().unlink(missing_ok=True)
            print("Gmail is disconnected. Also remove the app at https://myaccount.google.com/permissions")
            return
        if not connected():
            raise MailError("Gmail isn't connected. Run `uv run mail.py --connect` first.")
        print(f"gmail: {check_and_record()}")
    except MailError as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
