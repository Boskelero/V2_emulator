from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Tuple

from app.features.fivesim.storage import set_current_account, update_account_record
from app.features.my_telegram_local_browser.controller import run_proxied_mytelegram_full_flow

ACCOUNTS_ACTIVE_DIR = Path("data/accounts/active")
MYTG_PENDING_STATE = "MYTG_PENDING"
MYTG_API_FORM_PENDING_STATE = "MYTG_API_FORM_PENDING"
SESSION_PENDING_STATE = "SESSION_PENDING"
MYTG_DEFERRED_STATES = {MYTG_PENDING_STATE, MYTG_API_FORM_PENDING_STATE}
WORKFLOW_STATE_STAGE2_PENDING = "STAGE2_PENDING"
WORKFLOW_STATE_STAGE3_PENDING = "STAGE3_PENDING"


@dataclass
class Phase2MyTelegramSummary:
    selected: int = 0
    attempted: int = 0
    succeeded: int = 0
    skipped_cooldown: int = 0
    preserved_partial: int = 0


def run_phase2_mytg_deferred_accounts(
    parent_menu,
    *,
    max_accounts: Optional[int] = None,
    mode: str = "visible",
    phone_key: Optional[str] = None,
) -> Phase2MyTelegramSummary:
    runner = Phase2MyTelegramRunner(parent_menu=parent_menu, mode=mode)
    return runner.run(max_accounts=max_accounts, phone_key=phone_key)


class Phase2MyTelegramRunner:
    def __init__(self, *, parent_menu, mode: str = "visible"):
        self.parent = parent_menu
        self.logger = parent_menu.logger.getChild("phase2.mytg_runner")
        token = str(mode or "").strip().lower()
        self.mode = "visible" if token == "visible" else "headless"

    def run(self, *, max_accounts: Optional[int] = None, phone_key: Optional[str] = None) -> Phase2MyTelegramSummary:
        summary = Phase2MyTelegramSummary()
        self.logger.info("phase2_mytg_runner_start")
        self.logger.info("phase2_mytg_mode=%s", self.mode)

        backend = self.parent.device_manager.backends.get("ldplayer")
        if not backend:
            self.logger.warning("phase2_mytg_runner_no_backend")
            return summary

        pending_accounts = self._load_pending_accounts(phone_key=phone_key)
        if max_accounts is not None and max_accounts > 0:
            pending_accounts = pending_accounts[:max_accounts]

        for account_path, data in pending_accounts:
            phone_key = str(data.get("phone_key") or "").strip()
            if not phone_key:
                continue
            old_state = str(data.get("state") or "").strip()

            summary.selected += 1
            self.logger.info("phase2_mytg_account_selected phone_key=%s state=%s", phone_key, old_state or "unknown")

            cooldown_active, cooldown_until = self._is_cooldown_active(data)
            if cooldown_active:
                preserved_reason = f"mytelegram_cooldown_active:{cooldown_until or 'unknown'}"
                self.logger.info(
                    "phase2_mytg_skip_cooldown_active phone_key=%s until=%s",
                    phone_key,
                    cooldown_until or "unknown",
                )
                self._preserve_pending_state(
                    phone_key=phone_key,
                    runtime_name=(data.get("runtime_name") or None),
                    reason=preserved_reason,
                )
                self.logger.info("phase2_mytg_state_preserved reason=%s", preserved_reason)
                summary.skipped_cooldown += 1
                continue

            runtime_name = str(data.get("runtime_name") or "").strip() or None
            self._cleanup_previous_deferred_binding_context(
                backend=backend,
                next_runtime_name=runtime_name,
            )
            serial = self._prepare_runtime_and_get_serial(
                backend=backend,
                runtime_name=runtime_name,
                phone_key=phone_key,
            )
            if not serial:
                preserved_reason = "mytelegram_failed:no_adb_serial"
                self._preserve_pending_state(
                    phone_key=phone_key,
                    runtime_name=runtime_name,
                    reason=preserved_reason,
                )
                self.logger.info("phase2_mytg_state_preserved reason=%s", preserved_reason)
                summary.preserved_partial += 1
                continue

            set_current_account(phone_key, account_path)
            self.logger.info("phase2_mytg_flow_start phone_key=%s", phone_key)
            summary.attempted += 1

            ok, reason = run_proxied_mytelegram_full_flow(
                backend=backend,
                instance_name=runtime_name,
                adb=backend.adb,
                serial=serial,
                logger=self.logger.getChild(f"account.{phone_key}"),
                headless=(self.mode != "visible"),
            )
            self.logger.info("phase2_mytg_flow_result ok=%s reason=%s", bool(ok), reason or "none")

            if ok:
                update_account_record(
                    phone_key,
                    {
                        "state": SESSION_PENDING_STATE,
                        "workflow_state": WORKFLOW_STATE_STAGE3_PENDING,
                        "preserve": True,
                        "runtime_name": runtime_name,
                        "partial_reason": "mytelegram_ready_session_pending",
                        "rescue_needed": False,
                        "final_status": None,
                        "telegram": {"logged_in": True},
                        "my_telegram": {"configured": True},
                    },
                )
                self.logger.info(
                    "phase2_mytg_state_transition from=%s to=%s",
                    old_state or "unknown",
                    SESSION_PENDING_STATE,
                )
                summary.succeeded += 1
                continue

            latest = self._load_account_json(account_path)
            latest_cooldown_until = self._cooldown_until(latest)
            token = str(reason or "mytelegram_flow_failed").strip().lower()

            if token in {"app_creation_server_generic_error", "mytelegram_cooldown_active"}:
                preserved_reason = f"mytelegram_server_block_cooldown:{latest_cooldown_until or 'unknown'}"
            else:
                preserved_reason = f"mytelegram_failed:{token}"

            self._preserve_pending_state(
                phone_key=phone_key,
                runtime_name=runtime_name,
                reason=preserved_reason,
            )
            self.logger.info("phase2_mytg_state_preserved reason=%s", preserved_reason)
            summary.preserved_partial += 1

        return summary

    def _load_pending_accounts(self, *, phone_key: Optional[str] = None) -> list[tuple[Path, dict]]:
        items: list[tuple[Path, dict]] = []
        target_phone_key = str(phone_key or "").strip()
        if not ACCOUNTS_ACTIVE_DIR.exists():
            return items
        for path in ACCOUNTS_ACTIVE_DIR.glob("*.json"):
            data = self._load_account_json(path)
            if not data:
                continue
            current_phone_key = str(data.get("phone_key") or "").strip()
            if target_phone_key and current_phone_key != target_phone_key:
                continue
            if str(data.get("state") or "").strip() not in MYTG_DEFERRED_STATES:
                continue
            items.append((path, data))
        items.sort(key=lambda item: str((item[1] or {}).get("phone_key") or ""))
        return items

    def _prepare_runtime_and_get_serial(
        self,
        *,
        backend,
        runtime_name: Optional[str],
        phone_key: Optional[str],
    ) -> Optional[str]:
        target_runtime = str(runtime_name or "").strip()
        if not target_runtime:
            self.logger.warning(
                "phase2_mytg_runtime_owner_guard_failed phone_key=%s reason=runtime_name_missing",
                phone_key or "unknown",
            )
            return None

        runtime_inst = self._find_runtime_instance(backend, target_runtime)
        if runtime_inst is None:
            self.logger.warning(
                "phase2_mytg_runtime_owner_guard_failed phone_key=%s runtime_name=%s reason=runtime_not_found",
                phone_key or "unknown",
                target_runtime,
            )
            return None

        adb_port = getattr(runtime_inst, "adb_port", None)
        if not adb_port:
            self.logger.warning(
                "phase2_mytg_runtime_owner_guard_failed phone_key=%s runtime_name=%s reason=adb_port_missing",
                phone_key or "unknown",
                target_runtime,
            )
            return None

        devices_before_start = self._list_adb_devices(backend)
        try:
            backend.start(target_runtime)
        except Exception as exc:
            self.logger.warning("phase2_mytg_runtime_start_failed runtime=%s error=%s", target_runtime, exc)
        self._remember_deferred_runtime_context(
            backend=backend,
            runtime_name=target_runtime,
            serial=None,
        )

        serial = self._resolve_serial_for_runtime_port(backend=backend, adb_port=int(adb_port))
        if serial:
            self.logger.info(
                "deferred_runtime_attach_confirmed runtime_name=%s serial=%s method=port",
                target_runtime,
                serial,
            )
            self._remember_deferred_runtime_context(
                backend=backend,
                runtime_name=target_runtime,
                serial=serial,
            )
            return serial

        self.logger.warning(
            "deferred_runtime_port_resolution_failed runtime_name=%s adb_port=%s",
            target_runtime,
            int(adb_port),
        )
        serial, ambiguous_serial = self._resolve_verified_fallback_serial_after_launch(
            backend=backend,
            runtime_name=target_runtime,
            devices_before_start=devices_before_start,
        )
        if serial:
            self.logger.info(
                "deferred_runtime_fallback_serial_used runtime_name=%s serial=%s",
                target_runtime,
                serial,
            )
            self.logger.info(
                "deferred_runtime_attach_confirmed runtime_name=%s serial=%s method=verified_fallback",
                target_runtime,
                serial,
            )
            self._remember_deferred_runtime_context(
                backend=backend,
                runtime_name=target_runtime,
                serial=serial,
            )
            return serial
        self.logger.warning(
            "deferred_runtime_attach_rejected_ambiguous runtime_name=%s serial=%s",
            target_runtime,
            ambiguous_serial or "unknown",
        )

        self.logger.warning(
            "phase2_mytg_runtime_owner_guard_failed phone_key=%s runtime_name=%s reason=runtime_serial_unavailable",
            phone_key or "unknown",
            target_runtime,
        )
        return None

    def _find_runtime_instance(self, backend, runtime_name: str):
        target = str(runtime_name or "").strip().lower()
        if not target:
            return None
        try:
            for inst in backend.list_instances():
                if str(getattr(inst, "name", "")).strip().lower() == target:
                    return inst
        except Exception:
            return None
        return None

    def _resolve_serial_for_runtime_port(self, *, backend, adb_port: int) -> Optional[str]:
        if int(adb_port) <= 0:
            return None
        port_suffix = f":{int(adb_port)}"
        try:
            visible_devices = list(backend.adb.devices())
        except Exception:
            visible_devices = []
        for serial in visible_devices:
            token = str(serial or "").strip()
            if token.endswith(port_suffix):
                return token

        if hasattr(backend, "_adb_connect_port"):
            try:
                backend._adb_connect_port(int(adb_port))
            except Exception:
                pass
        try:
            after_connect = list(backend.adb.devices())
        except Exception:
            after_connect = []
        for serial in after_connect:
            token = str(serial or "").strip()
            if token.endswith(port_suffix):
                return token

        if hasattr(backend, "wait_for_adb_port"):
            try:
                waited = backend.wait_for_adb_port(set(after_connect), int(adb_port), timeout=45, interval=2)
            except Exception:
                waited = None
            waited_token = str(waited or "").strip()
            if waited_token.endswith(port_suffix):
                return waited_token
        return None

    def _list_adb_devices(self, backend) -> list[str]:
        try:
            return [str(item or "").strip() for item in list(backend.adb.devices()) if str(item or "").strip()]
        except Exception:
            return []

    def _resolve_verified_fallback_serial_after_launch(
        self,
        *,
        backend,
        runtime_name: str,
        devices_before_start: list[str],
    ) -> Tuple[Optional[str], Optional[str]]:
        before_set = {str(item or "").strip() for item in (devices_before_start or []) if str(item or "").strip()}
        after_list = self._list_adb_devices(backend)
        if not after_list:
            return None, None

        after_set = set(after_list)
        new_devices = [serial for serial in after_list if serial not in before_set]
        last_started_serial = str(getattr(backend, "last_started_serial", "") or "").strip()
        if last_started_serial and last_started_serial in new_devices:
            if len(new_devices) == 1:
                return last_started_serial, None
            return None, last_started_serial

        if len(new_devices) == 1:
            return new_devices[0], None
        if len(new_devices) > 1:
            return None, new_devices[0]
        if last_started_serial and last_started_serial in after_set:
            return None, last_started_serial
        if len(after_list) == 1:
            return None, after_list[0]
        return None, None

    def _cleanup_previous_deferred_binding_context(self, *, backend, next_runtime_name: Optional[str]) -> None:
        previous_runtime = str(getattr(backend, "_deferred_last_runtime_name", "") or "").strip()
        if previous_runtime and self._is_runtime_running(backend, previous_runtime):
            try:
                backend.stop(previous_runtime)
                if hasattr(backend, "_wait_until_state"):
                    try:
                        backend._wait_until_state(previous_runtime, state="stopped", timeout=20)
                    except Exception:
                        pass
                self.logger.info("deferred_previous_runtime_stopped runtime_name=%s", previous_runtime)
            except Exception as exc:
                self.logger.debug(
                    "deferred_previous_runtime_stop_failed runtime_name=%s error=%s",
                    previous_runtime,
                    exc,
                )
        setattr(backend, "_deferred_last_runtime_name", None)

        previous_serial = str(getattr(backend, "_deferred_last_serial", "") or "").strip()
        if not previous_serial:
            previous_serial = str(getattr(backend, "last_started_serial", "") or "").strip()
        if previous_serial:
            self.logger.info("deferred_serial_cache_cleared previous_serial=%s", previous_serial)
        setattr(backend, "_deferred_last_serial", None)
        setattr(backend, "last_started_serial", None)
        setattr(backend, "last_started_adb_port", None)

    def _remember_deferred_runtime_context(self, *, backend, runtime_name: Optional[str], serial: Optional[str]) -> None:
        setattr(backend, "_deferred_last_runtime_name", str(runtime_name or "").strip() or None)
        setattr(backend, "_deferred_last_serial", str(serial or "").strip() or None)

    def _is_runtime_running(self, backend, runtime_name: str) -> bool:
        wanted = str(runtime_name or "").strip().lower()
        if not wanted:
            return False
        try:
            for inst in backend.list_instances():
                if str(getattr(inst, "name", "") or "").strip().lower() != wanted:
                    continue
                return str(getattr(inst, "state", "") or "").strip().lower() == "running"
        except Exception:
            return False
        return False

    def _preserve_pending_state(self, *, phone_key: str, runtime_name: Optional[str], reason: str) -> None:
        update_account_record(
            phone_key,
            {
                "state": MYTG_PENDING_STATE,
                "workflow_state": WORKFLOW_STATE_STAGE2_PENDING,
                "preserve": True,
                "runtime_name": runtime_name,
                "partial_reason": reason,
                "rescue_needed": False,
                "final_status": None,
                "telegram": {"logged_in": True},
            },
        )

    def _is_cooldown_active(self, data: dict) -> tuple[bool, Optional[str]]:
        until = self._cooldown_until(data)
        dt = _parse_utc_datetime(until)
        if not dt:
            return False, until
        return dt > datetime.now(timezone.utc), until

    def _cooldown_until(self, data: dict) -> Optional[str]:
        mt = data.get("my_telegram") if isinstance(data.get("my_telegram"), dict) else {}
        raw = mt.get("next_allowed_mytg_attempt_at")
        text = str(raw or "").strip()
        return text or None

    def _load_account_json(self, path: Path) -> dict:
        try:
            payload = json.loads(path.read_text(encoding="utf-8") or "{}")
        except Exception:
            return {}
        return payload if isinstance(payload, dict) else {}


def _parse_utc_datetime(raw: Optional[str]) -> Optional[datetime]:
    text = str(raw or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except Exception:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
