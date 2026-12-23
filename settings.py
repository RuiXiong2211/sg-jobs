import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parent
ANY_PAY = 3000  # the bottom of the page's pay filter, meaning any pay


def load_profile() -> dict[str, Any]:
    path = ROOT / "profile.local.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def load_config() -> dict[str, Any]:
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    config["blocked"] += load_profile().get("blocked_companies") or []
    return config


def pay_target() -> int:
    return load_profile().get("monthly_pay_target") or ANY_PAY
