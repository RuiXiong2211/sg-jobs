import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from classify import title_key

DB_PATH = Path(__file__).parent / "data" / "jobs.db"
STATUSES = ("new", "shortlisted", "ready", "applied", "rejected", "hidden")
FIELDS = ("id", "source", "company", "title", "url", "location", "region", "role", "level", "posted", "description",
          "salary_min", "salary_max", "agency", "team", "view_only")
SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, source TEXT NOT NULL, company TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL, location TEXT,
  region TEXT, role TEXT, level TEXT, posted TEXT, description TEXT, salary_min INTEGER, salary_max INTEGER, agency INTEGER DEFAULT 0,
  team TEXT DEFAULT '', view_only INTEGER DEFAULT 0,
  salary_from_mcf INTEGER DEFAULT 0, duplicate INTEGER DEFAULT 0, closed INTEGER DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'new', notes TEXT NOT NULL DEFAULT '', first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, status_at TEXT
);
CREATE TABLE IF NOT EXISTS runs (source TEXT PRIMARY KEY, at TEXT NOT NULL, count INTEGER, error TEXT);
CREATE TABLE IF NOT EXISTS mails (
  id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, received TEXT NOT NULL, sender TEXT NOT NULL, subject TEXT NOT NULL, snippet TEXT NOT NULL,
  kind TEXT NOT NULL, job_id TEXT, candidates TEXT NOT NULL DEFAULT '[]', state TEXT NOT NULL DEFAULT 'open'
);
"""
ADDED_COLUMNS = {"status_at": "TEXT"}  # columns added after the first release, for older databases
MAIL_FIELDS = ("id", "thread_id", "received", "sender", "subject", "snippet", "kind", "job_id", "candidates", "state")


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@contextmanager
def connect(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(path or DB_PATH, timeout=30)
    connection.row_factory = sqlite3.Row
    try:
        connection.executescript(SCHEMA)
        columns = {row[1] for row in connection.execute("PRAGMA table_info(jobs)")}
        for column, kind in ADDED_COLUMNS.items():
            if column not in columns:
                connection.execute(f"ALTER TABLE jobs ADD COLUMN {column} {kind}")
        with connection:
            yield connection
    finally:
        connection.close()


def save_jobs(db: sqlite3.Connection, source: str, jobs: list[dict[str, Any]]) -> None:
    stamp = now()
    updates = ", ".join(f"{field}=excluded.{field}" for field in FIELDS if field != "id")
    db.executemany(
        f"INSERT INTO jobs ({', '.join(FIELDS)}, first_seen, last_seen) VALUES ({', '.join('?' * len(FIELDS))}, ?, ?) "
        f"ON CONFLICT(id) DO UPDATE SET {updates}, salary_from_mcf=0, last_seen=excluded.last_seen",
        [(*(job[field] for field in FIELDS), stamp, stamp) for job in jobs])
    db.execute("UPDATE jobs SET closed=1 WHERE source=?", (source,))
    db.executemany("UPDATE jobs SET closed=0 WHERE id=?", [(job["id"],) for job in jobs])


def save_run(db: sqlite3.Connection, source: str, count: int | None, error: str | None) -> None:
    db.execute("INSERT OR REPLACE INTO runs VALUES (?, ?, ?, ?)", (source, now(), count, error))


def save_mails(db: sqlite3.Connection, mails: list[dict[str, Any]]) -> None:
    db.executemany(f"INSERT OR IGNORE INTO mails ({', '.join(MAIL_FIELDS)}) VALUES ({', '.join('?' * len(MAIL_FIELDS))})",
                   [tuple(mail[field] for field in MAIL_FIELDS) for mail in mails])


def open_count(db: sqlite3.Connection, source: str) -> int:
    return db.execute("SELECT count(*) FROM jobs WHERE source=? AND closed=0", (source,)).fetchone()[0]


def link_duplicates(db: sqlite3.Connection) -> None:
    db.execute("UPDATE jobs SET duplicate=0")
    direct: dict[tuple[str, str], list[sqlite3.Row]] = {}
    for row in db.execute("SELECT id, company, title, salary_max FROM jobs WHERE source NOT IN ('mcf', 'manual', 'levels') AND closed=0"):
        direct.setdefault((row["company"], title_key(row["title"])), []).append(row)
    for row in db.execute("SELECT id, company, title, salary_min, salary_max, status FROM jobs WHERE source='mcf' AND closed=0").fetchall():
        matches = direct.get((row["company"], title_key(row["title"])))
        if not matches:
            continue
        if row["status"] == "new":
            db.execute("UPDATE jobs SET duplicate=1 WHERE id=?", (row["id"],))
        db.executemany("UPDATE jobs SET salary_min=?, salary_max=?, salary_from_mcf=1 WHERE id=? AND salary_max IS NULL",
                       [(row["salary_min"], row["salary_max"], match["id"]) for match in matches])
    # Levels.fyi lists jobs from other boards, so its copy of a job the app already has is a duplicate.
    known = set(direct) | {(row["company"], title_key(row["title"])) for row in db.execute("SELECT company, title FROM jobs WHERE source='mcf' AND closed=0")}
    db.executemany("UPDATE jobs SET duplicate=1 WHERE id=? AND status='new'",
                   [(row["id"],) for row in db.execute("SELECT id, company, title FROM jobs WHERE source='levels' AND closed=0").fetchall()
                    if (row["company"], title_key(row["title"])) in known])
