import re

NOT_TECH = re.compile(
    r"\b(sales|account (executive|manager|director)|recruit\w*|marketing|designer|product manager|program(me)? manager|"
    r"project manager|economist|mechanical|electrical|electronics?|civil|structural|manufactur\w*|hardware|data cent(er|re)|facilit\w+|"
    r"field service|process engineer|quality|industrial|chemical|construction|semiconductor|firmware|embedded|legal|"
    r"network|telecom\w*|rf|asic|fpga|pcba?|silicon|equipment|mainten\w+)\b", re.IGNORECASE)
ROLES = [
    ("fde", re.compile(r"forward[- ]deployed|\bdeployed engineer|\bfde\b", re.IGNORECASE)),
    ("architect", re.compile(r"\b(solutions?|applied ai|ai|cloud|software|technical|enterprise|application) (architect|consulting engineer)\b|"
                             r"\bsolutions? engineer|^field engineer,|\barchitect\b.*\b(ai|cloud|software|solutions?)\b", re.IGNORECASE)),
    ("ai", re.compile(r"(\b(ai|ml|mle|llm|genai|nlp|agents?|rag)\b|machine learning|deep learning|speech).*(engineer|developer|scientist|technical staff)|"
                      r"(engineer|developer|scientist|technical staff).*(\b(ai|ml|llm|genai|nlp|agents?)\b|machine learning)", re.IGNORECASE)),
    ("other", re.compile(r"\b(front[- ]?end|mobile|ios|android|devops|sre|site reliability|data engineer|security|support engineer|test|qa|"
                         r"infrastructure engineer|cloud engineer|data scientist|systems? engineer)\b", re.IGNORECASE)),
    ("software", re.compile(r"\b(software|back[- ]?end|full[- ]?stack|platform engineer|developer|technical staff|"
                            r"(product|python|java|golang|api|integration|applications?) engineer)", re.IGNORECASE)),
]
LEVELS = [
    ("junior", re.compile(r"\b(intern(ship)?|new grad\w*|graduate|apprentice|trainee|junior|fresh)\b", re.IGNORECASE)),
    ("manager", re.compile(r"\b(manager|director|head|chief|cto)\b", re.IGNORECASE)),
    ("lead", re.compile(r"\b(staff|principal|lead|distinguished|fellow)\b", re.IGNORECASE)),
    ("senior", re.compile(r"\b(senior|sr|snr|a?vp|iii)\b", re.IGNORECASE)),
]
TECHNICAL_STAFF = re.compile(r"members? of (the )?technical staff", re.IGNORECASE)
GLOBAL = re.compile(
    r"^(fully )?(remote|anywhere|global(ly)?|worldwide|apac|apj|asia([- ]pacific)?)"
    r"([\s,:()/–-]+(remote|anywhere|global(ly)?|worldwide|apac|apj|asia([- ]pacific)?))*[\s)]*$", re.IGNORECASE)
GLOBAL_TEXT = re.compile(
    r"\b(role|position|job) (is|can)\b[^.\n]{0,60}\b(executed|performed|done|based|remote)\b[^.\n]{0,40}(globally|worldwide|anywhere in the world)|"
    r"\bexecuted from anywhere[,.]", re.IGNORECASE)
LIMITED_TEXT = re.compile(r"executed (from|in) any(where| location) (in (?!the world)|between )", re.IGNORECASE)
AMOUNT = r"([\d,]+(?:\.\d+)?)\s*(k)?"
DASH = r"\s*(?:-|–|—|to)\s*"
SALARY_PATTERNS = [
    (re.compile(rf"(SGD|S\$|USD|US\$)\s*\$?\s*{AMOUNT}{DASH}(?:SGD|S\$|USD|US\$|\$)?\s*\$?\s*{AMOUNT}", re.IGNORECASE), True),
    (re.compile(rf"\$\s*{AMOUNT}{DASH}\$?\s*{AMOUNT}\s*(SGD|USD)", re.IGNORECASE), False),
]


def role_of(title: str) -> str | None:
    if NOT_TECH.search(title):
        return None
    return next((name for name, pattern in ROLES if pattern.search(title)), None)


def level_of(title: str) -> str:
    title = TECHNICAL_STAFF.sub("", title)
    return next((name for name, pattern in LEVELS if pattern.search(title)), "mid")


def region_of(location: str, remote: bool = False, description: str = "") -> str | None:
    if "singapore" in location.lower():
        return "singapore"
    if LIMITED_TEXT.search(description):
        return "restricted"
    if any(GLOBAL.match(part.strip()) for part in re.split(r"[;|]", location)) or GLOBAL_TEXT.search(description):
        return "global"
    if remote or "remote" in location.lower():
        return "restricted"
    return None


def monthly_sgd(low: float, high: float, currency: str, fx: dict[str, float], yearly: bool) -> tuple[int, int] | None:
    rate = fx.get(currency.upper())
    if not rate or not high:
        return None
    months = 12 if yearly else 1
    result = round(low / rate / months), round(high / rate / months)
    return result if 1000 <= result[1] <= 200_000 and result[0] <= result[1] else None


def _number(text: str, thousands: str | None) -> float:
    return float(text.replace(",", "") or 0) * (1000 if thousands else 1)


def salary_in(text: str, fx: dict[str, float]) -> tuple[int, int] | None:
    for pattern, currency_first in SALARY_PATTERNS:
        for match in pattern.finditer(text):
            groups = list(match.groups())
            currency = groups.pop(0) if currency_first else groups.pop()
            low_text, low_k, high_text, high_k = groups
            if not low_text.strip(",") or not high_text.strip(","):
                continue
            low, high = _number(low_text, low_k or high_k), _number(high_text, high_k)
            code = "USD" if currency.upper().startswith("US") else "SGD"
            found = monthly_sgd(low, high, code, fx, yearly=high >= 40_000)
            if found:
                return found
    return None


def company_name(raw: str, aliases: dict[str, str]) -> str:
    for pattern, name in aliases.items():
        if re.search(pattern, raw, re.IGNORECASE):
            return name
    cleaned = re.sub(r"[\s,.(]*\b(pte|private|ltd|limited|llp|inc|n\.a)\b.*$", "", raw, flags=re.IGNORECASE).strip(" ,.")
    return cleaned.title() if cleaned.isupper() and len(cleaned) > 4 else cleaned or raw


def title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", re.sub(r"\bsingapore\b", "", title.lower())).strip()


def is_blocked(text: str, blocked: list[str]) -> bool:
    return any(re.search(pattern, text, re.IGNORECASE) for pattern in blocked)
