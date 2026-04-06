from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

ACCOUNTS_DIR = Path("data/accounts")


def ensure_my_telegram_block(phone_key: str) -> Dict[str, Any]:
    path = ACCOUNTS_DIR / f"{phone_key}.json"
    data: Dict[str, Any] = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8") or "{}")
        except Exception:
            data = {}

    mt = data.get(
        "my_telegram",
        {
            "app_title": None,
            "short_name": None,
            "platform": "android",
            "api_id": None,
            "api_hash": None,
            "configured": False,
        },
    )
    data["my_telegram"] = mt
    _write(path, data)
    return data


def update_my_telegram_block(phone_key: str, updates: Dict[str, Any]) -> None:
    path = ACCOUNTS_DIR / f"{phone_key}.json"
    data = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8") or "{}")
        except Exception:
            data = {}
    mt = data.get("my_telegram", {})
    mt.update(updates)
    data["my_telegram"] = mt
    _write(path, data)


def _write(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
