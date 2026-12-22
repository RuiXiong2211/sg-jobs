"""Company logos. Finds each company's website through Levels.fyi, then saves the site's icon in assets/logos, which is committed.

The page loads logos from this app, never from other sites. Run `uv run logos.py [count]` to fetch more at once.
"""
import hashlib
import json
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

import db
from sources import LEVELS_GAP, levels_call

LOGOS = Path(__file__).parent / "assets" / "logos"
INDEX = LOGOS / "index.json"
RETRY_DAYS = 30
TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif", "image/x-icon": "ico", "image/vnd.microsoft.icon": "ico"}  # no SVG: it can carry scripts
MAX_BYTES = 300_000


def load_index() -> dict[str, dict]:
    try:
        return json.loads(INDEX.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def logo_file(company: str) -> Path | None:
    entry = load_index().get(company) or {}
    path = LOGOS / entry["file"] if entry.get("file") else None
    return path if path and path.is_file() else None


def available() -> list[str]:
    return sorted(name for name, entry in load_index().items() if entry.get("file") and (LOGOS / entry["file"]).is_file())


def website(company: str) -> str | None:
    """The company's web domain from its Levels.fyi profile, if Levels.fyi lists a company with exactly this name."""
    found = levels_call("search-companies", {"searchText": company, "limit": 5})
    time.sleep(LEVELS_GAP)
    match = next((item for item in found if item["name"].lower() == company.lower()), None)
    if not match:
        return None
    profile = levels_call("get-company", {"companyNameOrSlug": match["slug"]})
    time.sleep(LEVELS_GAP)
    host = urlsplit(profile.get("website") or "").hostname
    return host.removeprefix("www.") if host else None


def download(url: str) -> tuple[bytes, str] | None:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=20) as response:
            kind = TYPES.get(response.headers.get_content_type())
            data = response.read(MAX_BYTES + 1)
    except (OSError, ValueError):
        return None
    return (data, kind) if kind and 300 < len(data) <= MAX_BYTES else None


def icon(domain: str) -> tuple[bytes, str] | None:
    """The site's own large icon, else Google's favicon for the domain."""
    return download(f"https://{domain}/apple-touch-icon.png") or download(f"https://www.google.com/s2/favicons?domain={domain}&sz=128")


def update(limit: int = 15) -> str:
    """Looks up logos for up to `limit` companies, busiest first, skipping ones checked in the last RETRY_DAYS."""
    LOGOS.mkdir(parents=True, exist_ok=True)
    index, now = load_index(), time.time()
    with db.connect() as connection:
        names = [row[0] for row in connection.execute(
            "SELECT company FROM jobs WHERE closed=0 AND duplicate=0 AND view_only=0 GROUP BY company ORDER BY count(*) DESC")]
    todo = [name for name in names if name not in index or (not index[name].get("file") and now - index[name].get("checked", 0) > RETRY_DAYS * 86400)][:limit]
    added = 0
    for name in todo:
        try:
            domain = website(name)
        except (OSError, ValueError, KeyError) as error:
            return f"{added} logos added, stopped: {type(error).__name__}: {error}"[:300]
        entry: dict = {"checked": now, "domain": domain}
        found = icon(domain) if domain else None
        if found:
            data, kind = found
            entry["file"] = f"{hashlib.sha256(name.lower().encode()).hexdigest()[:16]}.{kind}"
            (LOGOS / entry["file"]).write_bytes(data)
            added += 1
        index[name] = entry
        INDEX.write_text(json.dumps(index, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return f"{added} logos added, {len(todo) - added} companies without one"


if __name__ == "__main__":
    print(update(int(sys.argv[1]) if len(sys.argv) > 1 else 15))
