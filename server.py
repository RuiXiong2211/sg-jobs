import hashlib
import json
import socket
import sqlite3
import threading
import webbrowser
from datetime import UTC, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

import db
import logos
import mail
from classify import level_of, role_of, title_key
from fetch import PROGRESS, fetch_all
from settings import ROOT, load_config, pay_target

PORT = 8799
HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
MAX_BODY = 100_000
SINGAPORE = timezone(timedelta(hours=8))
fetching = threading.Lock()


class BadRequest(Exception):
    pass


def start_fetch() -> bool:
    if not fetching.acquire(blocking=False):
        return False

    def run() -> None:
        try:
            fetch_all()
        finally:
            fetching.release()

    threading.Thread(target=run, daemon=True).start()
    return True


def tracked_companies() -> dict[str, str]:
    config = load_config()
    named = {**config["greenhouse"], **config["ashby"], **config["smartrecruiters"], **config["lever"], **config["workable"], **config["view_only"], **{name: name.lower() for name in [*config["recruitee"], *config["eightfold"], *config["workday"]]}}
    return named | {name: name.lower() for name in ("Amazon", "Netflix", "Google", "Apple", "Meta")} | {"IBM (HashiCorp)": "ibm"}


def list_jobs() -> dict[str, Any]:
    # Jobs posted more than max_age_days ago drop out, unless you shortlisted, applied to or otherwise tracked them.
    cutoff = (datetime.now(UTC) - timedelta(days=load_config().get("max_age_days", 182))).isoformat()
    with db.connect() as connection:
        rows = connection.execute(
            "SELECT id, source, company, title, url, location, region, role, level, posted, salary_min, salary_max, agency, team, view_only, "
            "salary_from_mcf, closed, status, notes, first_seen, status_at FROM jobs WHERE duplicate=0 AND (closed=0 OR status NOT IN ('new', 'hidden')) "
            "AND (status NOT IN ('new', 'hidden') OR COALESCE(posted, first_seen) >= ?)", (cutoff,))
        jobs = [dict(row) for row in rows]
        runs = [dict(row) for row in connection.execute("SELECT * FROM runs ORDER BY source")]
        mails = list_mails(connection)
    return {"jobs": jobs, "runs": runs, "fetching": fetching.locked(), "progress": dict(PROGRESS) if fetching.locked() else None, "tracked": tracked_companies(), "pay_target": pay_target(),
            "mails": mails, "gmail": mail.connected(), "logos": logos.available(), "manual_sites": load_config().get("manual_sites", [])}


def list_mails(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    mails = []
    for row in connection.execute("SELECT * FROM mails WHERE state='open' ORDER BY received DESC LIMIT 100").fetchall():
        ids = json.loads(row["candidates"])
        jobs = connection.execute(f"SELECT id, company, title, status FROM jobs WHERE id IN ({', '.join('?' * len(ids))})", ids).fetchall() if ids else []
        mails.append(dict(row) | {"candidates": [dict(job) for job in jobs]})
    return mails


def update_mail(body: dict[str, Any]) -> dict[str, Any]:
    action = body.get("action")
    if action not in ("accept", "dismiss"):
        raise BadRequest("Unknown action")
    with db.connect() as connection:
        row = connection.execute("SELECT * FROM mails WHERE id=? AND state='open'", (str(body.get("id")),)).fetchone()
        if not row:
            raise BadRequest("This email was already handled")
        if action == "dismiss":
            connection.execute("UPDATE mails SET state='dismissed' WHERE id=?", (row["id"],))
            return {"ok": True}
        job_id = str(body.get("job_id") or row["job_id"] or "")
        job = connection.execute("SELECT status, notes FROM jobs WHERE id=? AND view_only=0", (job_id,)).fetchone()
        if not job:
            raise BadRequest("Choose the job this email is about")
        status = mail.suggested_status(row["kind"], job["status"])
        received = datetime.fromisoformat(row["received"]).astimezone(SINGAPORE).date().isoformat()
        notes = f"{job['notes']}\n{received} Mail: {mail.NOTE[row['kind']]}: {row['subject']}".strip()[-5000:]
        connection.execute("UPDATE jobs SET status_at=CASE WHEN ?1 IS NOT NULL AND ?1 != status THEN ?4 ELSE status_at END, status=coalesce(?1, status), notes=?2 "
                           "WHERE id=?3", (status, notes, job_id, db.now()))
        connection.execute("UPDATE mails SET state='done', job_id=? WHERE id=?", (job_id, row["id"]))
    return {"ok": True, "status": status}


def job_description(job_id: str) -> dict[str, str]:
    with db.connect() as connection:
        row = connection.execute("SELECT description FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        raise BadRequest("Unknown job")
    return {"description": row["description"] or ""}


def update_job(body: dict[str, Any]) -> dict[str, bool]:
    status, notes = body.get("status"), body.get("notes")
    if status is not None and status not in db.STATUSES:
        raise BadRequest("Unknown status")
    if notes is not None and (not isinstance(notes, str) or len(notes) > 5000):
        raise BadRequest("Notes must be text under 5,000 characters")
    stamp = db.now()
    if "status_at" in body:  # Undo puts back the time the earlier status was set
        stamp = body["status_at"]
        if stamp is not None and (not isinstance(stamp, str) or len(stamp) > 40):
            raise BadRequest("Unknown time")
    with db.connect() as connection:
        changed = connection.execute(
            "UPDATE jobs SET status_at=CASE WHEN ?1 IS NOT NULL AND ?1 != status THEN ?4 ELSE status_at END, "
            "status=coalesce(?1, status), notes=coalesce(?2, notes) WHERE id=?3 AND view_only=0",
            (status, notes, str(body.get("id")), stamp)).rowcount
    if not changed:
        raise BadRequest("This job is view-only or doesn't exist")
    return {"ok": True}


def text_field(body: dict[str, Any], name: str) -> str:
    value = body.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > 1000:
        raise BadRequest(f"Enter a {name}")
    return value.strip()


def add_job(body: dict[str, Any]) -> dict[str, Any]:
    url, company, title = (text_field(body, name) for name in ("url", "company", "title"))
    if urlsplit(url).scheme not in ("http", "https"):
        raise BadRequest("The link must start with http or https")
    with db.connect() as connection:
        rows = connection.execute("SELECT id, title, view_only FROM jobs WHERE lower(company)=lower(?) AND closed=0", (company,)).fetchall()
        if any(row["view_only"] for row in rows):
            raise BadRequest(f"{company} is view-only")
        match = next((row["id"] for row in rows if title_key(row["title"]) == title_key(title)), None)
        if match:
            connection.execute("UPDATE jobs SET status_at=CASE WHEN status != 'shortlisted' THEN ? ELSE status_at END, status='shortlisted', duplicate=0 "
                               "WHERE id=?", (db.now(), match))
            return {"id": match, "matched": True}
        job = {"id": "manual:" + hashlib.sha256(url.encode()).hexdigest()[:16], "source": "manual", "company": company, "title": title, "url": url,
               "location": "Added by you", "region": "singapore", "role": role_of(title) or "other", "level": level_of(title), "posted": None,
               "description": "", "salary_min": None, "salary_max": None, "agency": 0, "team": "", "view_only": 0}
        stamp = datetime.now(UTC).isoformat(timespec="seconds")
        connection.execute(
            f"INSERT INTO jobs ({', '.join(job)}, status, status_at, first_seen, last_seen) VALUES ({', '.join('?' * len(job))}, 'shortlisted', ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET status_at=CASE WHEN status != 'shortlisted' THEN excluded.status_at ELSE status_at END, status='shortlisted'",
            (*job.values(), stamp, stamp, stamp))
    return {"id": job["id"], "matched": False}


class Handler(BaseHTTPRequestHandler):
    def reply(self, status: int, body: bytes, content_type: str = "application/json", cache: bool = False) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                                                    "img-src 'self' data:; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def reply_json(self, value: Any, status: int = 200) -> None:
        self.reply(status, json.dumps(value).encode())

    def allowed(self) -> bool:
        origin = self.headers.get("Origin")
        if self.headers.get("Host") in HOSTS and (origin is None or urlsplit(origin).netloc in HOSTS):
            return True
        self.reply_json({"error": "Not allowed"}, 403)
        return False

    def do_GET(self) -> None:
        if not self.allowed():
            return
        url = urlsplit(self.path)
        try:
            if url.path == "/":
                self.reply(200, (ROOT / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/api/jobs":
                self.reply_json(list_jobs())
            elif url.path == "/api/job":
                self.reply_json(job_description(parse_qs(url.query).get("id", [""])[0]))
            elif url.path == "/logo":
                path = logos.logo_file(parse_qs(url.query).get("company", [""])[0])
                if not path:
                    raise BadRequest("No logo")
                kind = {"jpg": "jpeg", "ico": "x-icon"}.get(path.suffix[1:], path.suffix[1:])
                self.reply(200, path.read_bytes(), f"image/{kind}", cache=True)
            else:
                self.reply_json({"error": "Not found"}, 404)
        except BadRequest as error:
            self.reply_json({"error": str(error)}, 400)

    def do_POST(self) -> None:
        if not self.allowed():
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if self.headers.get("Content-Type") != "application/json" or not 0 < length <= MAX_BODY:
                raise BadRequest("Send JSON")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise BadRequest("Send a JSON object")
            if self.path == "/api/job":
                self.reply_json(update_job(body))
            elif self.path == "/api/mail":
                self.reply_json(update_mail(body))
            elif self.path == "/api/add":
                self.reply_json(add_job(body))
            elif self.path == "/api/fetch":
                self.reply_json({"started": start_fetch()})
            else:
                self.reply_json({"error": "Not found"}, 404)
        except (BadRequest, ValueError) as error:
            self.reply_json({"error": str(error)}, 400)

    def log_message(self, format: str, *args: Any) -> None:
        pass


def main() -> None:
    address = f"http://127.0.0.1:{PORT}"
    with socket.socket() as probe:
        already_running = probe.connect_ex(("127.0.0.1", PORT)) == 0
    if already_running:
        webbrowser.open(address)
        return
    httpd = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"SG tech jobs is running at {address}. Close this window to stop it.", flush=True)
    webbrowser.open(address)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
