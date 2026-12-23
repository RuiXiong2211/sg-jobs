"""Loads the listings already on the public site into an empty database, so a run on a fresh machine (GitHub) keeps
when each job was first seen, the last good list for a source that fails now, and when Levels.fyi was last fetched.

Usage: python seed.py <site address>, then after the fetch, python seed.py --keep-levels
"""
import sys
from typing import Any

import db
from sources import get_json


def seed(data: dict[str, Any]) -> int:
    columns = (*db.FIELDS, "salary_from_mcf", "first_seen", "last_seen")
    rows = [job | {"description": job.get("preview", ""), "last_seen": job["first_seen"]} for job in data["jobs"]]  # the site carries only previews
    db.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with db.connect() as connection:
        if connection.execute("SELECT 1 FROM jobs LIMIT 1").fetchone():
            raise ValueError("the database already has jobs; this only fills an empty one")
        connection.executemany(f"INSERT INTO jobs ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
                               [tuple(row[column] for column in columns) for row in rows])
        connection.executemany("INSERT OR REPLACE INTO runs VALUES (?, ?, ?, ?)",
                               [(run["source"], run["at"], run["count"], None) for run in data["runs"]])
    return len(rows)


def keep_levels() -> None:
    """GitHub's servers get only part of Levels.fyi's results, so a run there adds to the list and never removes from it.
    The run on your own computer does the removing."""
    with db.connect() as connection:
        connection.execute("UPDATE jobs SET closed=0 WHERE source='levels'")
        db.link_duplicates(connection)


if __name__ == "__main__":
    if sys.argv[1] == "--keep-levels":
        keep_levels()
    else:
        print(f"loaded {seed(get_json(sys.argv[1].rstrip('/') + '/jobs.json'))} jobs from the site")
