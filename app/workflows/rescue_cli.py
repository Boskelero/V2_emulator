from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.features.my_telegram_local_browser.controller import (
    run_proxied_mytelegram_full_flow,
)
from app.features.session.controller import build_session
from app.features.fivesim.storage import update_account_record


PARTIAL_STATES = {"MYTG_PENDING", "MYTG_API_FORM_PENDING", "SESSION_PENDING"}
ACCOUNTS_ACTIVE_DIR = Path("data/accounts/active")
RESCUE_ADAPTIVE_MINUTES = (60, 180, 720)


class RescueMenu:
    def __init__(self, parent_menu):
        self.parent = parent_menu

    def show(self):
        while True:
            print("\n=== Rescue Tools ===")
            print("1) List partial accounts")
            print("2) Retry one account")
            print("3) Retry all ready accounts")
            print("4) Show cooling accounts")
            print("q) Back")
            choice = input("Select: ").strip().lower()
            if choice == "1":
                self.list_partial_accounts()
            elif choice == "2":
                self.retry_one()
            elif choice == "3":
                self.retry_all_ready()
            elif choice == "4":
                self.show_cooling()
            elif choice in {"q", "quit", "back"}:
                return
            else:
                print("Invalid selection.")

    # Listing ------------------------------------------------------------
    def _load_accounts(self):
        items = []
        if not ACCOUNTS_ACTIVE_DIR.exists():
            return items
        for path in ACCOUNTS_ACTIVE_DIR.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8") or "{}")
            except Exception:
                continue
            state = data.get("state")
            rescue_needed = data.get("rescue_needed")
            if rescue_needed or state in PARTIAL_STATES:
                items.append((path, data))
        return items

    def list_partial_accounts(self):
        items = self._load_accounts()
        if not items:
            print("No partial accounts.")
            return
        items = sorted(items, key=lambda x: self._cooldown_ready_key(x[1]), reverse=True)
        for path, data in items:
            mt = data.get("my_telegram") or {}
            cooldown_until = mt.get("cooldown_until")
            ready = self._is_ready(mt)
            status = "ready" if ready else f"cooldown until {cooldown_until}"
            print(
                f"{data.get('phone_key')} | state={data.get('state')} | reason={data.get('partial_reason')} | "
                f"runtime={data.get('runtime_name')} | {status} | next={mt.get('next_retry_method')}"
            )

    def show_cooling(self):
        items = [item for item in self._load_accounts() if not self._is_ready(item[1].get("my_telegram") or {})]
        if not items:
            print("No accounts in cooldown.")
            return
        for path, data in items:
            mt = data.get("my_telegram") or {}
            print(
                f"{data.get('phone_key')} | state={data.get('state')} | runtime={data.get('runtime_name')} | "
                f"cooldown_until={mt.get('cooldown_until')} | next={mt.get('next_retry_method')} | last_error={mt.get('last_error')}"
            )

    # Retry logic --------------------------------------------------------
    def retry_one(self):
        items = self._load_accounts()
        if not items:
            print("No partial accounts.")
            return
        for idx, (_, data) in enumerate(items, start=1):
            mt = data.get("my_telegram") or {}
            status = "ready" if self._is_ready(mt) else f"cooldown until {mt.get('cooldown_until')}"
            print(f"{idx}) {data.get('phone_key')} | state={data.get('state')} | {status}")
        choice = input("Select account number: ").strip()
        try:
            sel = int(choice) - 1
            if sel < 0 or sel >= len(items):
                raise ValueError
        except Exception:
            print("Invalid selection.")
            return
        path, data = items[sel]
        self._retry_account(data, force=False)

    def retry_all_ready(self):
        items = self._load_accounts()
        ready_items = [data for _, data in items if self._is_ready(data.get("my_telegram") or {})]
        if not ready_items:
            print("No ready partial accounts.")
            return
        for data in ready_items:
            self._retry_account(data, force=False)

    def _retry_account(self, data, force: bool, rescue_mode: str = "headless"):
        phone_key = data.get("phone_key")
        state = data.get("state")
        runtime_name = data.get("runtime_name")
        mt = data.get("my_telegram") or {}
        mode = "visible" if str(rescue_mode or "").strip().lower() == "visible" else "headless"
        if not force and not self._is_ready(mt):
            print(
                f"Account {phone_key} is in cooldown until {mt.get('cooldown_until')}. Next method: {mt.get('next_retry_method')}"
            )
            return

        backend = self.parent.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return
        if runtime_name:
            backend.start(runtime_name)
        serial = self.parent._get_any_serial(backend) or getattr(backend, "last_started_serial", None)
        if not serial:
            print("No ADB serial available for rescue.")
            return

        state_handlers = {
            "MYTG_API_FORM_PENDING": self._handle_mytg_proxied,
            "MYTG_PENDING": self._handle_mytg_proxied,
            "SESSION_PENDING": self._handle_session_build,
        }
        handler = state_handlers.get(state)
        if not handler:
            print(f"No handler for state {state}")
            return

        print(f"Retrying account {phone_key} (state={state}, mode={mode})...")
        if state in {"MYTG_API_FORM_PENDING", "MYTG_PENDING"}:
            handler(data, backend, runtime_name, serial, rescue_mode=mode)
        else:
            handler(data, backend, runtime_name, serial)

    # Handlers -----------------------------------------------------------
    def _handle_mytg_proxied(self, data, backend, runtime_name, serial, rescue_mode: str = "headless"):
        logger = self.parent.logger.getChild("rescue.mytg.proxied")
        phone_key = str(data.get("phone_key") or "").strip()
        mode = "visible" if str(rescue_mode or "").strip().lower() == "visible" else "headless"
        logger.info("rescue_mode=%s", mode)
        if mode == "visible":
            logger.info("rescue_visible_browser_requested")
        excluded_lines = set(_load_failed_http_proxy_blacklist(data))

        def _blacklist_proxy_line(proxy_line: str) -> None:
            if not phone_key:
                return
            _append_failed_http_proxy_line(phone_key=phone_key, proxy_line=proxy_line, logger=logger)
            excluded_lines.add(str(proxy_line or "").strip())

        ok, reason = run_proxied_mytelegram_full_flow(
            backend=backend,
            instance_name=runtime_name,
            adb=backend.adb,
            serial=serial,
            logger=logger,
            headless=(mode != "visible"),
            strict_rescue_mode=True,
            excluded_proxy_lines=excluded_lines,
            on_proxy_blacklist=_blacklist_proxy_line,
        )
        self._post_rescue_result(data, ok, reason or "mytg_proxied_rescue_failed")

    def _handle_session_build(self, data, backend, runtime_name, serial):
        logger = self.parent.logger.getChild("rescue.session")
        session_type = data.get("session_type") or "both"
        ok, session_string, session_reason = build_session(
            session_type=session_type, logger=logger, return_string=True, adb=backend.adb, serial=serial, backend=backend
        )
        reason = None if ok else (session_reason or "session_build_failed")
        self._post_rescue_result(data, ok, reason)

    def _post_rescue_result(self, data, ok: bool, reason: str | None):
        phone_key = data.get("phone_key")
        if not phone_key:
            return

        if ok:
            update_account_record(phone_key, {"rescue_needed": False})
            # account state updated by underlying flow (e.g., COMPLETE). If not, leave as is.
            print(f"Account {phone_key} rescue completed.")
        else:
            mt = data.get("my_telegram") or {}
            _increment_cooldown(phone_key, mt, failure_reason=reason or "rescue_failed")
            print(f"Account {phone_key} still pending (reason={reason}).")

    # Utils --------------------------------------------------------------
    def _is_ready(self, mt_block: dict) -> bool:
        cooldown_until = mt_block.get("cooldown_until")
        if not cooldown_until:
            return True
        try:
            until = datetime.fromisoformat(cooldown_until)
            return until <= datetime.now(timezone.utc)
        except Exception:
            return True

    def _cooldown_ready_key(self, data: dict) -> int:
        return 1 if self._is_ready(data.get("my_telegram") or {}) else 0


def _increment_cooldown(phone_key: str, mt_block: dict, failure_reason: str):
    account_data = _load_active_account_json(phone_key)
    failure_count = _get_rescue_failure_count_total(account_data) + 1
    adaptive_minutes_applied = _adaptive_minutes_for_count(failure_count)
    seconds = adaptive_minutes_applied * 60
    next_stage = _rescue_cooldown_stage_for_minutes(adaptive_minutes_applied)
    failure_token = str(failure_reason or "").strip().lower()
    now = datetime.now(timezone.utc)
    until = now + timedelta(seconds=seconds)
    patch = {
        "state": "MYTG_API_FORM_PENDING",
        "partial_reason": failure_reason,
        "preserve": True,
        "rescue_needed": True,
        "my_telegram": {
            "cooldown_until": until.isoformat(),
            "cooldown_stage": next_stage,
            "next_retry_method": "proxied_browser",
            "last_error": failure_reason,
            "last_retry_at": now.isoformat(),
            "rescue": {
                "failure_count_total": failure_count,
                "adaptive_cooldown_minutes": adaptive_minutes_applied,
                "adaptive_cooldown_policy": "60_180_720",
                "adaptive_last_failure_reason": failure_token,
                "adaptive_last_applied_at": now.isoformat(),
            },
        },
    }
    update_account_record(phone_key, patch)


def _load_active_account_json(phone_key: str) -> dict:
    key = str(phone_key or "").strip()
    if not key:
        return {}
    path = ACCOUNTS_ACTIVE_DIR / f"{key}.json"
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8") or "{}")
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _get_rescue_failure_count_total(payload: dict) -> int:
    mytg = payload.get("my_telegram") if isinstance(payload.get("my_telegram"), dict) else {}
    rescue = mytg.get("rescue") if isinstance(mytg.get("rescue"), dict) else {}
    raw = rescue.get("failure_count_total")
    try:
        value = int(raw)
    except Exception:
        return 0
    return value if value > 0 else 0


def _adaptive_minutes_for_count(count: int) -> int:
    if count <= 1:
        return RESCUE_ADAPTIVE_MINUTES[0]
    if count == 2:
        return RESCUE_ADAPTIVE_MINUTES[1]
    return RESCUE_ADAPTIVE_MINUTES[2]


def _rescue_cooldown_stage_for_minutes(minutes: int) -> str:
    if minutes <= RESCUE_ADAPTIVE_MINUTES[0]:
        return "cooldown_60m"
    if minutes <= RESCUE_ADAPTIVE_MINUTES[1]:
        return "cooldown_180m"
    return "cooldown_720m"


def _load_failed_http_proxy_blacklist(data: dict) -> list[str]:
    mytg = data.get("my_telegram") if isinstance(data.get("my_telegram"), dict) else {}
    rescue = mytg.get("rescue") if isinstance(mytg.get("rescue"), dict) else {}
    values = rescue.get("failed_http_proxy_lines")
    if not isinstance(values, list):
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in values:
        line = str(item or "").strip()
        if not line or line in seen:
            continue
        seen.add(line)
        cleaned.append(line)
    return cleaned


def _append_failed_http_proxy_line(*, phone_key: str, proxy_line: str, logger=None) -> None:
    target = str(proxy_line or "").strip()
    key = str(phone_key or "").strip()
    if not target or not key:
        return
    path = ACCOUNTS_ACTIVE_DIR / f"{key}.json"
    if not path.exists():
        return
    try:
        payload = json.loads(path.read_text(encoding="utf-8") or "{}")
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    existing = _load_failed_http_proxy_blacklist(payload)
    if target in existing:
        return
    existing.append(target)
    # Keep blacklist lightweight; most recent 200 entries are enough.
    existing = existing[-200:]
    update_account_record(
        key,
        {
            "my_telegram": {
                "rescue": {
                    "failed_http_proxy_lines": existing,
                }
            }
        },
    )
    if logger:
        logger.info("rescue_http_proxy_blacklisted line=%s", target)
