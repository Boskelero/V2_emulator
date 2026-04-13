from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.features.my_telegram_local_browser.controller import (
    run_local_browser_create_api_flow,
    run_local_browser_login_flow,
)
from app.features.session.controller import build_session
from app.features.fivesim.storage import update_account_record


PARTIAL_STATES = {"MYTG_PENDING", "MYTG_API_FORM_PENDING", "SESSION_PENDING"}
ACCOUNTS_ACTIVE_DIR = Path("data/accounts/active")
COOLDOWN_MAP = {
    "short_retry": ("cooldown_60m", 60 * 60),
    "cooldown_60m": ("cooldown_23h", 23 * 60 * 60),
    "cooldown_23h": ("cooldown_23h", 23 * 60 * 60),
}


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

    def _retry_account(self, data, force: bool):
        phone_key = data.get("phone_key")
        state = data.get("state")
        runtime_name = data.get("runtime_name")
        mt = data.get("my_telegram") or {}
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
            "MYTG_API_FORM_PENDING": self._handle_api_form,
            "MYTG_PENDING": self._handle_mytg_login,
            "SESSION_PENDING": self._handle_session_build,
        }
        handler = state_handlers.get(state)
        if not handler:
            print(f"No handler for state {state}")
            return

        print(f"Retrying account {phone_key} (state={state})...")
        handler(data, backend, runtime_name, serial)

    # Handlers -----------------------------------------------------------
    def _handle_api_form(self, data, backend, runtime_name, serial):
        logger = self.parent.logger.getChild("rescue.api_form")
        ok, reason = run_local_browser_create_api_flow(
            backend=backend,
            instance_name=runtime_name,
            adb=backend.adb,
            serial=serial,
            logger=logger,
        )
        self._post_rescue_result(data, ok, reason or "api_form_failed")

    def _handle_mytg_login(self, data, backend, runtime_name, serial):
        logger = self.parent.logger.getChild("rescue.mytg")
        ok, reason = run_local_browser_login_flow(
            backend=backend,
            instance_name=runtime_name,
            adb=backend.adb,
            serial=serial,
            logger=logger,
        )
        self._post_rescue_result(data, ok, reason or "mytg_login_failed")

    def _handle_session_build(self, data, backend, runtime_name, serial):
        logger = self.parent.logger.getChild("rescue.session")
        session_type = data.get("session_type") or "pyrogram"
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
    stage = mt_block.get("cooldown_stage") or "short_retry"
    next_stage, seconds = COOLDOWN_MAP.get(stage, ("cooldown_60m", 60 * 60))
    now = datetime.now(timezone.utc)
    until = now + timedelta(seconds=seconds)
    update_account_record(
        phone_key,
        {
            "state": "MYTG_API_FORM_PENDING",
            "partial_reason": failure_reason,
            "preserve": True,
            "rescue_needed": True,
            "my_telegram": {
                "cooldown_until": until.isoformat(),
                "cooldown_stage": next_stage,
                "next_retry_method": "local_browser",
                "last_error": failure_reason,
                "last_retry_at": now.isoformat(),
            },
        },
    )
