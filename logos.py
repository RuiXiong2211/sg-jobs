"""Company logos, saved in assets/logos, which is committed.

A logo comes from the employer's MyCareersFuture profile when it has one, else from the company's website, found through
Levels.fyi. The page loads logos from this app, never from other sites. Run `uv run logos.py [count]` to fetch more at once.
"""
import hashlib
import json
import re
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

import db
from settings import load_config
from sources import LEVELS_GAP, MCF_LOGOS, levels_call, mycareersfuture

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


LEGAL = re.compile(r"\b(pte|ltd|limited|inc|llc|corp|corporation|co|plc|singapore|sg)\b\.?")


def plain_name(name: str) -> str:
    """"IBM (HashiCorp)" -> "ibm", "Acme Singapore Pte. Ltd." -> "acme"."""
    name = LEGAL.sub(" ", re.sub(r"\(.*?\)", " ", name.lower()))
    return re.sub(r"[^a-z0-9]+", " ", name).strip()


def same_company(ours: str, theirs: str) -> bool:
    """Same name, or one is the other plus more words: "JPMorgan" and "JPMorgan Chase", "Standard Chartered Bank" and "Standard Chartered"."""
    a, b = plain_name(ours), plain_name(theirs)
    return bool(a and b) and (a == b or a.startswith(b + " ") or b.startswith(a + " "))


def website(company: str) -> str | None:
    """The company's web domain from its Levels.fyi profile, if Levels.fyi lists a company by this name."""
    found = levels_call("search-companies", {"searchText": re.sub(r"\(.*?\)", "", company).strip() or company, "limit": 5})
    time.sleep(LEVELS_GAP)
    match = next((item for item in found if same_company(company, item["name"])), None)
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
    """The site's own large icon, else the favicon from Google's or DuckDuckGo's icon service."""
    return (download(f"https://{domain}/apple-touch-icon.png") or download(f"https://www.{domain}/apple-touch-icon.png")
            or download(f"https://www.google.com/s2/favicons?domain={domain}&sz=128") or download(f"https://icons.duckduckgo.com/ip3/{domain}.ico"))


def update(limit: int = 15, fixed: dict[str, str | None] | None = None, patient: bool = True) -> str:
    """Saves logos for companies without one, busiest first. MyCareersFuture logos cost nothing, so only the Levels.fyi
    lookups count toward `limit`. A company Levels.fyi didn't know is asked again after RETRY_DAYS.
    `patient` waits out Levels.fyi's rate limit; a fetch passes False so it never waits minutes for logos.
    `fixed` (config's logo_domains) sets a company's domain by hand where the name matched the wrong company; None means no logo."""
    fixed = load_config().get("logo_domains", {}) if fixed is None else fixed
    LOGOS.mkdir(parents=True, exist_ok=True)
    index, now = load_index(), time.time()
    with db.connect() as connection:
        names = [row[0] for row in connection.execute(
            "SELECT company FROM jobs WHERE closed=0 AND duplicate=0 AND view_only=0 GROUP BY company ORDER BY count(*) DESC")]
    for name, domain in fixed.items():  # redo a logo saved before its domain was fixed by hand
        if name in index and index[name].get("domain") != domain:
            if index[name].get("file"):
                (LOGOS / index[name]["file"]).unlink(missing_ok=True)
            del index[name]
    todo = [name for name in names if not index.get(name, {}).get("file")
            and (name in MCF_LOGOS or name not in index or now - index[name].get("checked", 0) > RETRY_DAYS * 86400)]
    added = asked = 0
    for name in todo:
        found = download(MCF_LOGOS[name]) if name in MCF_LOGOS and name not in fixed else None
        entry: dict = {"checked": now, "domain": index.get(name, {}).get("domain")}
        if name in fixed:
            domain = entry["domain"] = fixed[name]
            found = icon(domain) if domain else None
        elif found:
            entry["from"] = "mycareersfuture"
        elif asked >= limit:
            continue
        else:
            asked += 1
            for attempt in range(4):
                try:
                    entry["domain"] = website(name)
                    break
                except ValueError as error:  # Levels.fyi's free limit is shared with the whole network, so it can run out early
                    if "limit" not in str(error) or attempt == 3 or not patient:
                        return f"{added} logos added, stopped: {error}"[:300]
                    time.sleep(30 * (attempt + 1))
                except (OSError, KeyError) as error:
                    return f"{added} logos added, stopped: {type(error).__name__}: {error}"[:300]
            found = icon(entry["domain"]) if entry["domain"] else None
        if found:
            data, kind = found
            entry["file"] = f"{hashlib.sha256(name.lower().encode()).hexdigest()[:16]}.{kind}"
            (LOGOS / entry["file"]).write_bytes(data)
            added += 1
        index[name] = entry
        INDEX.write_text(json.dumps(index, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    left = sum(1 for name in names if not index.get(name, {}).get("file"))
    return f"{added} logos added, {left} companies still without one"


if __name__ == "__main__":
    mycareersfuture(load_config())  # fills MCF_LOGOS
    print(update(int(sys.argv[1]) if len(sys.argv) > 1 else 15))
