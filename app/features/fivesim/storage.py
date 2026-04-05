from __future__ import annotations

import json
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

ACCOUNTS_DIR = Path("data/accounts")
ACCOUNTS_DIR.mkdir(parents=True, exist_ok=True)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_existing(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8") or "{}")
    except Exception:
        return {}


def _write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _parse_proxy(proxy_line: str | None) -> Dict[str, Any]:
    if not proxy_line:
        return {"raw": None, "host": None, "port": None, "username": None, "password": None}
    parts = proxy_line.strip().split(":")
    host = parts[0] if len(parts) > 0 else None
    port = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
    user = parts[2] if len(parts) > 2 else None
    pwd = parts[3] if len(parts) > 3 else None
    return {"raw": proxy_line, "host": host, "port": port or 0, "username": user, "password": pwd}


def create_account_record(
    *,
    phone_number: str,
    order_id: str,
    proxy_line: str | None,
    package: str,
    country: str,
    service: str,
) -> Path:
    phone_key = phone_number.lstrip("+")
    path = ACCOUNTS_DIR / f"{phone_key}.json"
    existing = _load_existing(path)
    now = _utc_now_iso()

    data = {
        "phone_number": phone_number,
        "phone_key": phone_key,
        "provider": "5sim",
        "order_id": order_id,
        "status": "NUMBER_RESERVED",
        "country": country,
        "service": service,
        "proxy": _parse_proxy(proxy_line),
        "telegram": {
            "package": package,
            "app_opened": True,
            "phone_entered": False,
            "code_requested": False,
            "code_received": False,
            "logged_in": False,
        },
        "pyrogram": {"session_string": None, "session_saved_at": None},
        "failure": {"has_failed": False, "step": None, "reason": None},
        "timestamps": {"created_at": now, "updated_at": now},
    }

    if existing:
        data.update(existing)  # preserve any future data fields
        data["timestamps"]["updated_at"] = now

    _write_json(path, data)
    return path


def update_account_record(phone_key: str, updates: Dict[str, Any]) -> None:
    path = ACCOUNTS_DIR / f"{phone_key}.json"
    data = _load_existing(path)
    now = _utc_now_iso()
    data.update(updates)
    timestamps = data.get("timestamps", {})
    timestamps["updated_at"] = now
    data["timestamps"] = timestamps
    _write_json(path, data)

