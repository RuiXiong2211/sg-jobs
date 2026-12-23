import socket
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta

import db
import logos
import mail
from settings import load_config, load_profile
from sources import all_sources, exchange_rates

LOCK_PORT = 8798
PROGRESS: dict = {"done": 0, "total": 0, "waiting": [], "step": None}  # read by the server while a fetch it started is running


def fetch_all(only: list[str] | None = None) -> bool:
    db.DB_PATH.parent.mkdir(exist_ok=True)
    with socket.socket() as lock:
        try:
            lock.bind(("127.0.0.1", LOCK_PORT))
        except OSError:
            print("A fetch is already running")
            return False
        run_sources(only)
    return True


def publishes_now(setting: object, hour: int) -> bool:
    """publish_site in your profile: true publishes after every fetch, "evening" only after a fetch started between 8pm
    and 8am, which leaves the morning's publish to GitHub."""
    return not 8 <= hour < 20 if setting == "evening" else bool(setting)


def too_soon(source: str, hours: float) -> bool:
    """True if `source` last ran less than `hours` ago. Levels.fyi is fetched at most once a day; the free MCP server is meant for light personal use."""
    with db.connect() as connection:
        row = connection.execute("SELECT at FROM runs WHERE source=?", (source,)).fetchone()
    return bool(row) and datetime.now(UTC) - datetime.fromisoformat(row[0]) < timedelta(hours=hours)


def run_sources(only: list[str] | None) -> None:
    config = load_config()
    started = time.monotonic()
    sources = {name: load for name, load in all_sources(config, exchange_rates()).items() if not only or name in only}
    if not only and "levels" in sources and too_soon("levels", config.get("levels_every_hours", 20)):
        del sources["levels"]  # its jobs from the last run stay listed
    PROGRESS.update(done=0, total=len(sources) + 1, waiting=sorted(sources), step=None)  # +1 for duplicates, Gmail and logos
    one_at_a_time = {company.lower() for company in config["workday"]}  # Workday sites share rate limits
    with ThreadPoolExecutor(8) as pool, ThreadPoolExecutor(1) as queue:
        pending = {(queue if name in one_at_a_time else pool).submit(load): name for name, load in sources.items()}
        for done in as_completed(pending):
            name = pending[done]
            with db.connect() as connection:
                try:
                    jobs = done.result()
                    if not jobs and db.open_count(connection, name) > 2:
                        raise ValueError("returned no matching jobs, kept the previous list")
                    db.save_jobs(connection, name, jobs)
                    db.save_run(connection, name, len(jobs), None)
                    message = f"{len(jobs)} jobs"
                except Exception as error:  # noqa: BLE001
                    message = f"{type(error).__name__}: {error}"[:300]
                    db.save_run(connection, name, None, message)
            PROGRESS["done"] += 1
            PROGRESS["waiting"] = [other for other in PROGRESS["waiting"] if other != name]  # a new list, so the server never reads one mid-change
            print(f"{time.monotonic() - started:5.1f}s {name}: {message}", flush=True)
    PROGRESS["step"] = "Checking Gmail and company logos"
    with db.connect() as connection:
        db.link_duplicates(connection)
    if (mail_result := mail.check_and_record()) is not None:
        print(f"{time.monotonic() - started:5.1f}s gmail: {mail_result}", flush=True)
    try:  # MyCareersFuture logos and hand-set domains only; Levels.fyi lookups are left to `uv run logos.py`
        print(f"{time.monotonic() - started:5.1f}s logos: {logos.update(limit=0, patient=False)}", flush=True)
    except Exception as error:  # noqa: BLE001
        print(f"logos: {type(error).__name__}: {error}", flush=True)
    PROGRESS["done"] = PROGRESS["total"]


if __name__ == "__main__":
    print(f"--- {db.now()}")
    hour = datetime.now().hour  # when it started, since a fetch takes a while
    if fetch_all(sys.argv[1:] or None) and publishes_now(load_profile().get("publish_site"), hour):
        import publish  # here, not at the top: publish imports the server, which imports this file

        publish.main()
