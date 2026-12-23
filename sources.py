import gzip
import html
import json
import re
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any

from classify import company_name, is_blocked, level_of, monthly_sgd, region_of, role_of, salary_in

Job = dict[str, Any]
Fx = dict[str, float]
META_CACHE = Path(__file__).parent / "data" / "meta_cache.json"
WORKDAY_CACHE = Path(__file__).parent / "data" / "workday_cache.json"
WORKDAY_GAP = 3.0  # seconds between requests; bursts get the bot check
WORKDAY_PAUSE = 30 * 60
workday_lock, workday_cache_lock = threading.Lock(), threading.Lock()
workday_last = 0.0
workday_paused: dict[str, float] = {}
MAX_PAGES = 15
MCF_LOGO_HOST = "https://static.mycareersfuture.gov.sg/"
MCF_LOGOS: dict[str, str] = {}  # company -> logo the employer uploaded to MyCareersFuture, filled while fetching
AGENCY = re.compile(r"recruit|search|randstad|michael page|personnel|manpower|staffing|talent|"
                    r"robert walters|\bhays|jobster|jobline|scientec|persol|allegis|adecco", re.IGNORECASE)


def request(url: str, body: dict | None = None, limit: int = -1, retry_rate_limit: bool = True) -> bytes:
    headers = {"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"}
    if limit < 0:
        headers["Accept-Encoding"] = "gzip"
    data = json.dumps(body).encode() if body is not None else None
    for wait in (3, 10, None):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=45) as response:
                raw = response.read(limit)
                return gzip.decompress(raw) if response.headers.get("Content-Encoding") == "gzip" else raw
        except urllib.error.HTTPError as error:
            if wait is None or error.code not in (429, 500, 502, 503, 504) or (error.code == 429 and not retry_rate_limit):
                raise
            if error.code == 429:  # Too many requests: wait as long as asked, and longer than for a server error
                asked = error.headers.get("Retry-After", "")
                wait = min(60, int(asked)) if asked.isdigit() else wait * 5
            time.sleep(wait)
    raise AssertionError("unreachable")


def get_json(url: str, body: dict | None = None) -> Any:
    return json.loads(request(url, body))


def plain(markup: str | None) -> str:
    text = html.unescape(html.unescape(markup or ""))
    text = re.sub(r"<(br|/p|/li|/h\d|/div)[^>]*>", "\n", text)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"\s*\n\s*", "\n", re.sub(r"[ \t\xa0]+", " ", text)).strip()


def iso(value: Any) -> str | None:
    if not value:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, UTC).isoformat(timespec="seconds")
    text = re.sub(r"\s+", " ", str(value)).replace(" UTC", "+00:00")
    for pattern in ("%B %d, %Y", "%d %b %Y"):
        try:
            return datetime.strptime(text, pattern).replace(tzinfo=UTC).isoformat(timespec="seconds")
        except ValueError:
            pass
    parsed = datetime.fromisoformat(text)
    parsed = parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat(timespec="seconds")


def make_job(source: str, key: Any, company: str, title: str, url: str, location: str, posted: Any, *,
             remote: bool = False, description: str = "", salary: tuple[int, int] | None = None, agency: bool = False,
             team: str = "", view_only: bool = False) -> Job | None:
    title = html.unescape(title).strip()
    role, region = role_of(title), region_of(location, remote, description)
    if not view_only and not (role and region):
        return None
    return {
        "id": f"{source}:{key}", "source": source, "company": company, "title": title, "url": url, "location": location[:300],
        "region": region or "singapore", "role": role or "nontech", "level": level_of(title), "posted": iso(posted), "description": description[:20_000],
        "salary_min": salary[0] if salary else None, "salary_max": salary[1] if salary else None, "agency": int(agency),
        "team": team, "view_only": int(view_only),
    }


def kept(jobs: list[Job | None]) -> list[Job]:
    return list({job["id"]: job for job in jobs if job}.values())


def greenhouse(company: str, slug: str, fx: Fx, collapse: bool = False, view_only: bool = False) -> list[Job]:
    jobs, seen = [], set()
    for item in get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true")["jobs"]:
        title = item["title"]
        if collapse:
            title = re.sub(r" - [^-]+, [^-]+$", "", title)
            if title in seen:
                continue
            seen.add(title)
        description = plain(item.get("content"))
        jobs.append(make_job(slug, item["id"], company, title, item["absolute_url"], item["location"]["name"],
                             item.get("first_published"), description=description, salary=salary_in(description, fx), view_only=view_only,
                             team="; ".join(team["name"] for team in item.get("departments") or [])))
    return kept(jobs)


def ashby_salary(item: dict, fx: Fx) -> tuple[int, int] | None:
    for part in (item.get("compensation") or {}).get("summaryComponents") or []:
        if part["compensationType"] == "Salary" and part.get("maxValue") and part["interval"] in ("1 YEAR", "1 MONTH"):
            return monthly_sgd(part.get("minValue") or 0, part["maxValue"], part["currencyCode"] or "", fx, part["interval"] == "1 YEAR")
    return salary_in(item.get("descriptionPlain") or "", fx)


def ashby(company: str, slug: str, fx: Fx) -> list[Job]:
    data = get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true")
    jobs = []
    for item in data["jobs"]:
        if not item.get("isListed", True):
            continue
        places = [item["location"], *(place["location"] for place in item.get("secondaryLocations") or [])]
        jobs.append(make_job(slug, item["id"], company, item["title"], item["jobUrl"], "; ".join(places), item["publishedAt"],
                             remote=item.get("workplaceType") == "Remote", description=item.get("descriptionPlain") or "",
                             salary=ashby_salary(item, fx)))
    return kept(jobs)


def parse_hn(post: dict, fx: Fx) -> Job | None:
    """A top-level comment in "Ask HN: Who is hiring?", which by convention starts with "Company | Role | Location | ..."."""
    raw = post.get("text") or ""
    text, header = plain(raw.replace("<p>", "\n<p>")), plain(re.split(r"<p>|<br>", raw, maxsplit=1)[0])  # HN never closes its <p> tags
    parts = [part.strip() for part in header.split("|") if part.strip()]
    if len(parts) < 2:
        return None
    title = next((part for part in parts[1:] if role_of(part)), None)
    if not title:
        return None
    company = re.sub(r"\s*\(.*?\)\s*$", "", parts[0]).strip()[:100]
    location = "; ".join(part for part in parts[1:] if part != title)
    return make_job("hn", post["id"], company, title[:200], f"https://news.ycombinator.com/item?id={post['id']}", location, post.get("created_at"),
                    remote=bool(re.search(r"\bremote\b", header, re.IGNORECASE)), description=text, salary=salary_in(text, fx))


def hacker_news(fx: Fx) -> list[Job]:
    """This month's "Ask HN: Who is hiring?" thread, read through Hacker News' public search API."""
    stories = get_json("https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=10")["hits"]
    story = next((hit for hit in stories if hit["title"].lower().startswith("ask hn: who is hiring")), None)
    if not story:
        raise ValueError("couldn't find this month's Who is hiring thread")
    thread = get_json(f"https://hn.algolia.com/api/v1/items/{story['objectID']}")
    return kept([parse_hn(post, fx) for post in thread.get("children") or []])


LEVELS_MCP = "https://mcp.levels.fyi/"
LEVELS_GAP = 3.5  # seconds between calls: Levels.fyi's free tier allows 20 calls a minute


def levels_call(tool: str, arguments: dict) -> Any:
    """Calls a tool on Levels.fyi's public MCP server (JSON-RPC over HTTP) and returns the tool's JSON result."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}).encode()
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "User-Agent": "sg-tech-jobs"}
    for wait in (60, None):
        try:
            with urllib.request.urlopen(urllib.request.Request(LEVELS_MCP, data=body, headers=headers), timeout=60) as response:
                text = response.read().decode()
            break
        except urllib.error.HTTPError as error:
            if error.code != 429 or wait is None:
                raise
            time.sleep(wait)  # over the rate limit: wait for the next minute
    found = re.search(r"^data: (.+)$", text, re.MULTILINE)
    reply = json.loads(found.group(1) if found else text)
    if "error" in reply:
        raise ValueError(f"Levels.fyi: {reply['error'].get('message')}")
    result = reply["result"]
    content = result["content"][0]["text"]
    if result.get("isError"):
        raise ValueError(f"Levels.fyi: {content[:200]}")
    return json.loads(content)


def parse_levels(item: dict, config: dict, fx: Fx) -> Job | None:
    if is_blocked(f"{item['company']} {item['title']}", config["blocked"]):
        return None
    pay = item.get("baseSalaryRange") or {}
    salary = monthly_sgd(pay.get("min") or pay["max"], pay["max"], pay.get("currency") or "USD", fx, True) if pay.get("max") else None
    location = "; ".join(item.get("locations") or []) or "Singapore"
    return make_job("levels", item["jobId"], company_name(item["company"], config["company_aliases"]), item["title"], item["url"], location,
                    item.get("postedAt"), remote=item.get("workArrangement") == "remote", salary=salary, agency=bool(AGENCY.search(item["company"])))


def levels_fyi(config: dict, fx: Fx) -> list[Job]:
    """Singapore jobs from Levels.fyi's job search. Each page lists up to 2 jobs per company, newest first."""
    found: list[Job | None] = []
    for term in config["levels_searches"]:
        offset = None
        for _ in range(config["levels_pages"]):
            arguments: dict[str, Any] = {"query": term, "locationSlug": "singapore", "employmentTypes": ["full_time"], "sortBy": "date_published", "limit": 25}
            if offset:
                arguments["offset"] = offset
            data = levels_call("search-jobs", arguments)
            found += [parse_levels(item, config, fx) for item in data["jobs"]]
            time.sleep(LEVELS_GAP)
            offset = data.get("nextOffset")
            if not offset:
                break
    return kept(found)


def workable(company: str, slug: str, _: Fx) -> list[Job]:
    jobs: list[Job | None] = []
    page: dict[str, Any] = {"query": "", "location": []}
    for _page in range(MAX_PAGES):
        data = get_json(f"https://apply.workable.com/api/v3/accounts/{slug}/jobs", page)
        for item in data["results"]:
            places = [", ".join(part for part in (place.get("city"), place.get("country")) if part) for place in item.get("locations") or [item.get("location") or {}]]
            remote = bool(item.get("remote")) or item.get("workplace") == "remote"
            jobs.append(make_job(slug, item["shortcode"], company, item["title"], f"https://apply.workable.com/{slug}/j/{item['shortcode']}/",
                                 "; ".join(place for place in places if place) + ("; Remote" if remote else ""), item.get("published"), remote=remote))
        if not data.get("nextPage"):
            break
        page["token"] = data["nextPage"]
    return kept(jobs)


def recruitee(company: str, host: str, fx: Fx) -> list[Job]:
    jobs = []
    for item in get_json(f"https://{host}/api/offers/")["offers"]:
        description = plain(f"{item['description']}<br>{item.get('requirements') or ''}")
        jobs.append(make_job(company.lower(), item["id"], company, item["title"], item["careers_url"], item["location"],
                             item["published_at"], description=description, salary=salary_in(description, fx)))
    return kept(jobs)


def smartrecruiters(company: str, slug: str, _: Fx) -> list[Job]:
    jobs, offset = [], 0
    while offset < 100 * MAX_PAGES:
        data = get_json(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100&country=sg&offset={offset}")
        jobs += [make_job(slug, item["id"], company, item["name"], f"https://jobs.smartrecruiters.com/{item['company']['identifier']}/{item['id']}",
                          "Singapore", item["releasedDate"]) for item in data["content"]]
        offset += 100
        if offset >= data["totalFound"] or not data["content"]:
            break
    return kept(jobs)


def eightfold(company: str, host: str, domain: str) -> list[Job]:
    jobs, start = [], 0
    while start < 10 * MAX_PAGES:
        data = get_json(f"https://{host}/api/pcsx/search?domain={domain}&query=&location=Singapore&start={start}")["data"]
        jobs += [make_job(company.lower(), item["id"], company, item["name"], f"https://{host}{item['positionUrl']}", "; ".join(item["locations"]),
                          item["postedTs"]) for item in data["positions"]]
        start += 10
        if start >= data["count"] or not data["positions"]:
            break
        time.sleep(2)
    return kept(jobs)


class WorkdayBusy(Exception):
    pass


def workday_get(host: str, url: str, body: dict | None = None) -> Any:
    """Workday's sites refuse bursts, some with a bot check, so requests go one at a time with a gap, and a refusal pauses that site
    without retrying. The app never tries to pass the check."""
    global workday_last
    with workday_lock:
        if time.monotonic() < workday_paused.get(host, 0.0):
            raise WorkdayBusy("Workday asked us to slow down. Skipped until the next fetch")
        time.sleep(max(0.0, workday_last + WORKDAY_GAP - time.monotonic()))
        try:
            return json.loads(request(url, body, retry_rate_limit=False))
        except urllib.error.HTTPError as error:
            if error.code == 429:
                workday_paused[host] = time.monotonic() + WORKDAY_PAUSE
                challenged = error.headers is not None and error.headers.get("Cf-Mitigated") == "challenge"
                reason = "Its site showed a bot check" if challenged else "Workday asked us to slow down"
                raise WorkdayBusy(f"{reason}. Skipped until the next fetch") from error
            raise
        finally:
            workday_last = time.monotonic()


def workday(company: str, host: str, site: str, fx: Fx) -> list[Job]:
    base = f"https://{host}.myworkdayjobs.com/wday/cxs/{host.split('.')[0]}/{site}"
    paths: dict[str, None] = {}
    offset, total = 0, 1
    while offset < min(total, 20 * MAX_PAGES):
        data = workday_get(host, f"{base}/jobs", {"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": "Singapore"})
        total = data["total"] or total
        paths |= {item["externalPath"]: None for item in data["jobPostings"] if role_of(item.get("title") or "") and "externalPath" in item}
        offset += 20
        if not data["jobPostings"]:
            break
    with workday_cache_lock:
        everything = json.loads(WORKDAY_CACHE.read_text(encoding="utf-8")) if WORKDAY_CACHE.exists() else {}
    cache: dict[str, dict] = everything.get(host, {})
    try:
        for path in paths:
            if path not in cache:
                item = workday_get(host, f"{base}{path}")["jobPostingInfo"]
                cache[path] = {key: item.get(key) for key in ("id", "title", "externalUrl", "location", "additionalLocations", "startDate", "jobDescription")}
    finally:
        with workday_cache_lock:
            everything = json.loads(WORKDAY_CACHE.read_text(encoding="utf-8")) if WORKDAY_CACHE.exists() else {}
            everything[host] = {path: item for path, item in cache.items() if path in paths}
            WORKDAY_CACHE.parent.mkdir(exist_ok=True)
            WORKDAY_CACHE.write_text(json.dumps(everything), encoding="utf-8")
    jobs = []
    for path in paths:
        item = cache[path]
        description = plain(item.get("jobDescription"))
        places = "; ".join([item["location"], *(item.get("additionalLocations") or [])])
        jobs.append(make_job(company.lower(), item["id"], company, item["title"], item["externalUrl"], places, item["startDate"],
                             description=description, salary=salary_in(description, fx)))
    return kept(jobs)


def ibm(fx: Fx) -> list[Job]:
    data = get_json("https://www-api.ibm.com/search/api/v2", {
        "appId": "careers", "scopes": ["careers2"], "query": {"bool": {"must": []}}, "post_filter": {"term": {"field_keyword_05": "Singapore"}},
        "size": 100, "sort": [{"dcdate": "desc"}], "lang": "zz", "localeSelector": {}, "sm": {"query": "", "lang": "zz"},
        "_source": ["title", "url", "description", "dcdate"]})
    jobs = []
    for hit in data["hits"]["hits"]:
        item = hit["_source"]
        description = plain(item.get("description"))
        jobs.append(make_job("ibm", item["url"].rsplit("=", 1)[-1], "IBM (HashiCorp)", item["title"], item["url"], "Singapore", item["dcdate"],
                             description=description, salary=salary_in(description, fx)))
    return kept(jobs)


def lever(company: str, slug: str, fx: Fx) -> list[Job]:
    jobs = []
    for item in get_json(f"https://api.lever.co/v0/postings/{slug}?mode=json"):
        places = item["categories"].get("allLocations") or [item["categories"].get("location") or ""]
        description = "\n".join([item.get("descriptionPlain") or "", *(plain(f"{part['text']}<br>{part['content']}") for part in item.get("lists") or [])])
        jobs.append(make_job(slug, item["id"], company, item["text"], item["hostedUrl"], "; ".join(places), item["createdAt"] / 1000,
                             remote=item.get("workplaceType") == "remote", description=description, salary=salary_in(description, fx)))
    return kept(jobs)


def amazon(fx: Fx) -> list[Job]:
    jobs, offset = [], 0
    while offset < 100 * MAX_PAGES:
        data = get_json("https://www.amazon.jobs/en/search.json?normalized_country_code%5B%5D=SGP&result_limit=100"
                        f"&sort=recent&offset={offset}")
        for item in data["jobs"]:
            description = plain(f"{item['description']}<br>{item['basic_qualifications']}<br>{item['preferred_qualifications']}")
            jobs.append(make_job("amazon", item["id_icims"], "Amazon", item["title"], "https://www.amazon.jobs" + item["job_path"],
                                 "Singapore", item["posted_date"], description=description, salary=salary_in(description, fx)))
        offset += 100
        if offset >= data["hits"] or not data["jobs"]:
            break
    return kept(jobs)


def netflix(_: Fx) -> list[Job]:
    jobs, start = [], 0
    while start < 10 * MAX_PAGES:
        data = get_json(f"https://explore.jobs.netflix.net/api/apply/v2/jobs?domain=netflix.com&location=Singapore&num=10&start={start}")
        jobs += [make_job("netflix", item["id"], "Netflix", item["name"], item["canonicalPositionUrl"], "; ".join(item["locations"]),
                          item["t_create"]) for item in data["positions"]]
        start += 10
        if start >= data["count"] or not data["positions"]:
            break
    return kept(jobs)


def parse_google(page: str) -> tuple[list[Job | None], int]:
    match = re.search(r"AF_initDataCallback\(\{key: 'ds:1'.*?data:(.*?), sideChannel", page, re.DOTALL)
    if not match:
        raise ValueError("Google careers page layout changed")
    data = json.loads(match[1])
    jobs = []
    for item in data[0] or []:
        places = "; ".join(place[0] for place in item[9] or [])
        description = plain("<br>".join(part[1] for part in (item[10], item[3], item[4]) if part and part[1]))
        jobs.append(make_job("google", item[0], "Google", item[1],
                             f"https://www.google.com/about/careers/applications/jobs/results/{item[0]}", places,
                             item[12][0] if item[12] else None, description=description))
    return jobs, data[2] or 0


def google(_: Fx) -> list[Job]:
    jobs: list[Job | None] = []
    for page in range(1, MAX_PAGES + 1):
        url = f"https://www.google.com/about/careers/applications/jobs/results/?location=Singapore&sort_by=date&page={page}"
        found, total = parse_google(request(url).decode())
        jobs += found
        if page * 20 >= total:
            break
    return kept(jobs)


def parse_apple(page: str) -> tuple[list[Job | None], int]:
    match = re.search(r'__staticRouterHydrationData = JSON\.parse\((".*?")\);', page, re.DOTALL)
    if not match:
        raise ValueError("Apple careers page layout changed")
    data = json.loads(json.loads(match[1]))["loaderData"]["search"]
    jobs = [make_job("apple", item["positionId"], "Apple", item["postingTitle"],
                     f"https://jobs.apple.com/en-sg/details/{item['positionId']}/{item['transformedPostingTitle']}", "Singapore",
                     item["postDateInGMT"], description=plain(item.get("jobSummary"))) for item in data["searchResults"]]
    return jobs, data["totalRecords"]


def apple(_: Fx) -> list[Job]:
    jobs: list[Job | None] = []
    for page in range(1, MAX_PAGES + 1):
        found, total = parse_apple(request(f"https://jobs.apple.com/en-sg/search?location=singapore-SGP&sort=newest&page={page}").decode())
        jobs += found
        if page * 20 >= total:
            break
    return kept(jobs)


def parse_meta(url: str, page: str) -> dict[str, str]:
    match = re.search(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', page, re.DOTALL)
    if not match:
        raise ValueError(f"no job data at {url}")
    data = json.loads(match[1])
    places = "; ".join(place["name"] for place in data.get("jobLocation") or [])
    description = plain("<br>".join(data.get(part) or "" for part in ("description", "responsibilities", "qualifications")))
    return {"title": data["title"], "places": places, "posted": data["datePosted"], "description": description}


def meta(_: Fx) -> list[Job]:
    cache = json.loads(META_CACHE.read_text(encoding="utf-8")) if META_CACHE.exists() else {}
    urls = re.findall(r"<loc>(https://www\.metacareers\.com/[^<]+)</loc>", request("https://www.metacareers.com/jobsearch/sitemap.xml").decode())
    if not urls:
        raise ValueError("Meta sitemap is empty")

    def load(url: str) -> tuple[str, dict[str, str]] | None:
        try:
            return url, parse_meta(url, request(url, limit=60_000).decode(errors="ignore"))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    new = [url for url in urls if url not in cache]
    with ThreadPoolExecutor(8) as pool:
        loaded = dict(result for result in pool.map(load, new) if result)
    current = set(urls)
    cache = {url: page for url, page in (cache | loaded).items() if url in current}
    META_CACHE.write_text(json.dumps(cache), encoding="utf-8")
    if len(new) > 20 and len(loaded) < len(new) / 2:
        raise ValueError(f"only {len(loaded)} of {len(new)} new Meta pages loaded")
    return kept([make_job("meta", url.rstrip("/").rsplit("/", 1)[-1], "Meta", page["title"], url, page["places"], page["posted"],
                          description=page["description"]) for url, page in cache.items()])


def mycareersfuture(config: dict) -> list[Job]:
    """Tech searches use mcf_min_monthly; finance pay starts lower, so its searches have their own floor."""
    searches = [(term, config["mcf_min_monthly"]) for term in config["mcf_searches"]]
    searches += [(term, config.get("mcf_finance_min_monthly", config["mcf_min_monthly"])) for term in config.get("mcf_finance_searches", [])]

    def search(term: str, floor: int) -> list[Job | None]:
        found: list[Job | None] = []
        for page in range(MAX_PAGES):
            data = get_json(f"https://api.mycareersfuture.gov.sg/v2/search?limit=100&page={page}",
                            {"search": term, "salary": floor, "sortBy": ["new_posting_date"]})
            found += [parse_mcf(item, config) for item in data["results"]]
            if (page + 1) * 100 >= data["total"] or not data["results"]:
                break
        return found

    with ThreadPoolExecutor(3) as pool:
        return kept([job for jobs in pool.map(lambda pair: search(*pair), searches) for job in jobs])


def parse_mcf(item: dict, config: dict) -> Job | None:
    details, posted_by = item["metadata"], item["postedCompany"]["name"]
    raw = (item.get("hiringCompany") or {}).get("name") or posted_by
    if is_blocked(f"{raw} {posted_by} {item['title']}", config["blocked"]):
        return None
    pay = item.get("salary") or {}
    monthly = (pay.get("type") or {}).get("salaryType") == "Monthly"
    salary = monthly_sgd(pay.get("minimum") or 0, pay["maximum"], "SGD", {"SGD": 1}, False) if monthly and pay.get("maximum") else None
    agency = details.get("isPostedOnBehalf") or AGENCY.search(raw)
    company = company_name(raw, config["company_aliases"])
    logo = item["postedCompany"].get("logoUploadPath") or ""
    if raw == posted_by and logo.startswith(MCF_LOGO_HOST):  # an agency's posting carries the agency's logo, not the employer's
        MCF_LOGOS[company] = logo
    return make_job("mcf", item["uuid"], company, item["title"], details["jobDetailsUrl"],
                    "Singapore", details["newPostingDate"], salary=salary, agency=bool(agency))


def exchange_rates() -> Fx:
    try:
        rates = get_json("https://api.frankfurter.dev/v1/latest?base=SGD")["rates"]
    except (OSError, ValueError, KeyError):
        rates = {}
    return {**rates, "SGD": 1.0}


def all_sources(config: dict, fx: Fx) -> dict[str, Callable[[], list[Job]]]:
    sources: dict[str, Callable[[], list[Job]]] = {}
    for company, slug in config["greenhouse"].items():
        sources[slug] = partial(greenhouse, company, slug, fx, collapse=company in config["collapse_cities"])
    for company, slug in config["view_only"].items():
        sources[slug] = partial(greenhouse, company, slug, fx, view_only=True)
    for company, slug in config["ashby"].items():
        sources[slug] = partial(ashby, company, slug, fx)
    for kind, fetcher in (("smartrecruiters", smartrecruiters), ("lever", lever), ("workable", workable)):
        for company, slug in config[kind].items():
            sources[slug] = partial(fetcher, company, slug, fx)
    for company, (host, domain) in config["eightfold"].items():
        sources[company.lower()] = partial(eightfold, company, host, domain)
    for company, (host, site) in config["workday"].items():
        sources[company.lower()] = partial(workday, company, host, site, fx)
    for company, host in config["recruitee"].items():
        sources[company.lower()] = partial(recruitee, company, host, fx)
    for name, load in (("amazon", amazon), ("netflix", netflix), ("google", google), ("apple", apple), ("meta", meta), ("ibm", ibm)):
        sources[name] = partial(load, fx)
    sources["mcf"] = partial(mycareersfuture, config)
    sources["hn"] = partial(hacker_news, fx)
    if config.get("levels_searches"):
        sources["levels"] = partial(levels_fyi, config, fx)
    return sources
