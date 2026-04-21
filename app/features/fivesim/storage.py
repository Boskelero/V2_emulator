from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.features.telegram.config import load_telegram_config

from .models import FiveSimOrder, FiveSimSMS

ACCOUNTS_ACTIVE_DIR = Path("data/accounts/active")
ACCOUNTS_SUCCESS_DIR = Path("data/accounts/success")
ACCOUNTS_FAILED_DIR = Path("data/accounts/failed")
RUNTIME_DIR = Path("data/runtime")
CURRENT_POINTER = RUNTIME_DIR / "current_account.json"
ORDERS_FILE = RUNTIME_DIR / "fivesim_orders.json"

for p in (ACCOUNTS_ACTIVE_DIR, ACCOUNTS_SUCCESS_DIR, ACCOUNTS_FAILED_DIR, RUNTIME_DIR):
    p.mkdir(parents=True, exist_ok=True)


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
    package: str | None,
    country: str,
    service: str,
    operator: str | None = None,
    price: float | None = None,
    status: str = "NUMBER_RESERVED",
    job_id: str | None = None,
    session_type: str | None = None,
    runtime_name: str | None = None,
    preserve: bool | None = None,
    partial_reason: str | None = None,
    final_status: str | None = None,
) -> Path:
    phone_key = phone_number.lstrip("+")
    path = ACCOUNTS_ACTIVE_DIR / f"{phone_key}.json"
    existing = _load_existing(path)
    now = _utc_now_iso()

    # resolve package: prefer provided, else config default
    resolved_pkg = package or load_telegram_config().package

    data = {
        "phone_number": phone_number,
        "phone_key": phone_key,
        "provider": "fivesim",
        "order_id": order_id,
        "status": status,
        "state": status,  # backward-compatible initial state
        "workflow_state": "NEW",
        "job_id": job_id,
        "session_type": session_type or "both",
        "runtime_name": runtime_name,
        "preserve": bool(preserve) if preserve is not None else False,
        "partial_reason": partial_reason,
        "final_status": final_status,
        "country": country,
        "service": service,
        "operator": operator,
        "price": price,
        "proxy": _parse_proxy(proxy_line),
        "sms": [],
        "telegram": {
            "package": resolved_pkg,
            "app_opened": True,
            "phone_entered": False,
            "code_requested": False,
            "code_received": False,
            "logged_in": False,
        },
        "my_telegram": {
            "app_title": None,
            "short_name": None,
            "platform": "android",
            "api_id": None,
            "api_hash": None,
            "configured": False,
        },
        "pyrogram": {"session_string": None, "session_saved_at": None},
        "failure": {"has_failed": False, "step": None, "reason": None},
        "timestamps": {"created_at": now, "updated_at": now},
        "last_updated_at": now,
    }

    if existing:
        data = _deep_merge(existing, data)  # preserve any future data fields
        data["timestamps"]["updated_at"] = now

    _write_json(path, data)
    set_current_account(phone_key, path)
    return path


def update_account_record(phone_key: str, updates: Dict[str, Any]) -> None:
    path = ACCOUNTS_ACTIVE_DIR / f"{phone_key}.json"
    data = _load_existing(path)
    now = _utc_now_iso()
    data = _deep_merge(data, updates)
    timestamps = data.get("timestamps", {})
    timestamps["updated_at"] = now
    data["timestamps"] = timestamps
    data["last_updated_at"] = now
    _write_json(path, data)


def update_current_account(updates: Dict[str, Any]) -> None:
    """
    Update the currently pointed account file (from current_account.json).
    Falls back to active-dir update if phone_key is present but account_path missing.
    """
    pointer = get_current_account() or {}
    phone_key = pointer.get("phone_key")
    account_path = pointer.get("account_path")
    print(f"[DEBUG] update_current_account: pointer={pointer}")
    if account_path:
        path = Path(account_path)
        data = _load_existing(path)
    elif phone_key:
        path = ACCOUNTS_ACTIVE_DIR / f"{phone_key}.json"
        data = _load_existing(path)
    else:
        print("[DEBUG] update_current_account: no pointer, no phone_key; skipping")
        return

    now = _utc_now_iso()
    data = _deep_merge(data, updates)
    timestamps = data.get("timestamps", {})
    timestamps["updated_at"] = now
    data["timestamps"] = timestamps
    data["last_updated_at"] = now
    _write_json(Path(path), data)
    print(f"[DEBUG] update_current_account: wrote file {path}")


def set_current_account(phone_key: str, path: Path) -> None:
    CURRENT_POINTER.parent.mkdir(parents=True, exist_ok=True)
    CURRENT_POINTER.write_text(
        json.dumps({"phone_key": phone_key, "account_path": str(path)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def get_current_account() -> Dict[str, Any] | None:
    if not CURRENT_POINTER.exists():
        return None
    try:
        return json.loads(CURRENT_POINTER.read_text(encoding="utf-8") or "{}")
    except Exception:
        return None


def load_current_account_record() -> Dict[str, Any] | None:
    pointer = get_current_account()
    if not pointer:
        return None
    path = Path(pointer.get("account_path", ""))
    if not path.exists():
        return None
    return _load_existing(path)


def move_account_to_success(phone_key: str) -> None:
    _move_account(phone_key, ACCOUNTS_SUCCESS_DIR)


def move_account_to_failed(phone_key: str) -> None:
    _move_account(phone_key, ACCOUNTS_FAILED_DIR)


def _move_account(phone_key: str, dest_dir: Path) -> None:
    src = ACCOUNTS_ACTIVE_DIR / f"{phone_key}.json"
    if not src.exists():
        return
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / src.name
    src.replace(dest)


# Order runtime storage --------------------------------------------------------
def _load_orders() -> Dict[str, Any]:
    if not ORDERS_FILE.exists():
        return {}
    try:
        return json.loads(ORDERS_FILE.read_text(encoding="utf-8") or "{}")
    except Exception:
        return {}


def _write_orders(data: Dict[str, Any]) -> None:
    ORDERS_FILE.parent.mkdir(parents=True, exist_ok=True)
    ORDERS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def upsert_order(order) -> None:
    orders = _load_orders()
    now = _utc_now_iso()
    sms_list = getattr(order, "sms", None) or []
    order_id = getattr(order, "order_id", None) or getattr(order, "id", None)
    if not order_id:
        return
    payload = {
        "provider": "fivesim",
        "order_id": order_id,
        "phone_number": getattr(order, "phone_number", None) or getattr(order, "phone", None),
        "country": getattr(order, "country", None),
        "operator": getattr(order, "operator", None),
        "product": getattr(order, "product", None),
        "price": getattr(order, "price", None),
        "status": getattr(order, "status", None),
        "sms": [_sms_to_dict(s) for s in sms_list] if sms_list else [],
        "created_at": getattr(order, "created_at", None) or now,
        "updated_at": now,
        "expires_at": getattr(order, "expires_at", None),
    }
    existing = orders.get(order.order_id, {})
    orders[order.order_id] = _deep_merge(existing, payload)
    _write_orders(orders)


def update_order_status(
    order_id: str,
    *,
    status: Optional[str] = None,
    sms: Optional[List[FiveSimSMS]] = None,
    code: Optional[str] = None,
) -> None:
    orders = _load_orders()
    if order_id not in orders:
        orders[order_id] = {"order_id": order_id, "provider": "fivesim"}
    entry = orders[order_id]
    if status:
        entry["status"] = status
    if sms is not None:
        entry["sms"] = [_sms_to_dict(s) for s in sms]
    if code:
        entry["sms_code"] = code
    entry["updated_at"] = _utc_now_iso()
    orders[order_id] = entry
    _write_orders(orders)


def list_orders(active_only: bool = True) -> List[Dict[str, Any]]:
    orders = _load_orders()
    values = list(orders.values())
    if not active_only:
        return values
    terminal = {"FINISHED", "CANCELED", "CANCELLED", "BANNED"}
    return [o for o in values if (o.get("status") or "").upper() not in terminal]


def get_order(order_id: str) -> Dict[str, Any] | None:
    orders = _load_orders()
    return orders.get(order_id)


# Merging helper ---------------------------------------------------------------
def _sms_to_dict(sms) -> Dict[str, Any]:
    if isinstance(sms, dict):
        return sms
    return {
        "text": getattr(sms, "text", None),
        "code": getattr(sms, "code", None),
        "sender": getattr(sms, "sender", None),
        "created_at": getattr(sms, "created_at", None),
    }


def _deep_merge(base: Dict[str, Any], incoming: Dict[str, Any]) -> Dict[str, Any]:
    result = dict(base) if base else {}
    for k, v in (incoming or {}).items():
        if isinstance(v, dict) and isinstance(result.get(k), dict):
            result[k] = _deep_merge(result.get(k, {}), v)
        else:
            result[k] = v
    return result
