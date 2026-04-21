from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

from app.features.fivesim.storage import set_current_account, update_account_record
from app.features.session.controller import build_session

ACCOUNTS_ACTIVE_DIR = Path("data/accounts/active")
SESSION_PENDING_STATE = "SESSION_PENDING"
COMPLETE_STATE = "COMPLETE"
WORKFLOW_STATE_STAGE3_PENDING = "STAGE3_PENDING"
WORKFLOW_STATE_COMPLETE = "COMPLETE"


@dataclass
class Phase3SessionSummary:
    selected: int = 0
    attempted: int = 0
    succeeded: int = 0
    preserved_partial: int = 0


def run_phase3_session_deferred_accounts(
    parent_menu,
    *,
    max_accounts: Optional[int] = None,
    phone_key: Optional[str] = None,
) -> Phase3SessionSummary:
    runner = Phase3SessionRunner(parent_menu=parent_menu)
    return runner.run(max_accounts=max_accounts, phone_key=phone_key)


class Phase3SessionRunner:
    def __init__(self, *, parent_menu):
        self.parent = parent_menu
        self.logger = parent_menu.logger.getChild("phase3.session_runner")

    def run(self, *, max_accounts: Optional[int] = None, phone_key: Optional[str] = None) -> Phase3SessionSummary:
        summary = Phase3SessionSummary()
        self.logger.info("phase3_session_runner_start")

        backend = self.parent.device_manager.backends.get("ldplayer")
        if not backend:
            self.logger.warning("phase3_session_runner_no_backend")
            return summary

        pending_accounts = self._load_session_pending_accounts(phone_key=phone_key)
        if max_accounts is not None and max_accounts > 0:
            pending_accounts = pending_accounts[:max_accounts]

        for account_path, data in pending_accounts:
            phone_key = str(data.get("phone_key") or "").strip()
            if not phone_key:
                continue

            summary.selected += 1
            self.logger.info(
                "phase3_session_account_selected phone_key=%s state=%s",
                phone_key,
                SESSION_PENDING_STATE,
            )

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
                reason = "session_build_failed:no_adb_serial"
                self._preserve_session_pending_state(
                    phone_key=phone_key,
                    runtime_name=runtime_name,
                    reason=reason,
                )
                self.logger.info("phase3_session_state_preserved reason=%s", reason)
                summary.preserved_partial += 1
                continue

            set_current_account(phone_key, account_path)
            session_type = str(data.get("session_type") or "both").strip() or "both"
            self.logger.info(
                "phase3_session_build_start phone_key=%s session_type=%s",
                phone_key,
                session_type,
            )
            summary.attempted += 1

            ok, _session_string, session_reason = build_session(
                session_type=session_type,
                logger=self.logger.getChild(f"account.{phone_key}"),
                return_string=True,
                adb=backend.adb,
                serial=serial,
                backend=backend,
            )
            normalized_reason = (session_reason or ("none" if ok else "session_build_failed")).strip()
            self.logger.info(
                "phase3_session_build_result ok=%s reason=%s",
                bool(ok),
                normalized_reason,
            )

            if ok:
                self._normalize_success_complete_state(
                    phone_key=phone_key,
                    runtime_name=runtime_name,
                )
                self.logger.info(
                    "phase3_session_state_transition from=%s to=%s",
                    SESSION_PENDING_STATE,
                    COMPLETE_STATE,
                )
                summary.succeeded += 1
                continue

            self._preserve_session_pending_state(
                phone_key=phone_key,
                runtime_name=runtime_name,
                reason=normalized_reason,
            )
            self.logger.info("phase3_session_state_preserved reason=%s", normalized_reason)
            summary.preserved_partial += 1

        return summary

    def _load_session_pending_accounts(self, *, phone_key: Optional[str] = None) -> list[tuple[Path, dict]]:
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
            if str(data.get("state") or "").strip() != SESSION_PENDING_STATE:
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
                "phase3_session_runtime_owner_guard_failed phone_key=%s reason=runtime_name_missing",
                phone_key or "unknown",
            )
            return None

        runtime_inst = self._find_runtime_instance(backend, target_runtime)
        if runtime_inst is None:
            self.logger.warning(
                "phase3_session_runtime_owner_guard_failed phone_key=%s runtime_name=%s reason=runtime_not_found",
                phone_key or "unknown",
                target_runtime,
            )
            return None

        adb_port = getattr(runtime_inst, "adb_port", None)
        if not adb_port:
            self.logger.warning(
                "phase3_session_runtime_owner_guard_failed phone_key=%s runtime_name=%s reason=adb_port_missing",
                phone_key or "unknown",
                target_runtime,
            )
            return None

        devices_before_start = self._list_adb_devices(backend)
        try:
            backend.start(target_runtime)
        except Exception as exc:
            self.logger.warning("phase3_session_runtime_start_failed runtime=%s error=%s", target_runtime, exc)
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
            "phase3_session_runtime_owner_guard_failed phone_key=%s runtime_name=%s reason=runtime_serial_unavailable",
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

    def _normalize_success_complete_state(self, *, phone_key: str, runtime_name: Optional[str]) -> None:
        patch = {
            "state": COMPLETE_STATE,
            "workflow_state": WORKFLOW_STATE_COMPLETE,
            "final_status": COMPLETE_STATE,
            "preserve": True,
            "rescue_needed": False,
            "partial_reason": None,
        }
        if runtime_name is not None:
            patch["runtime_name"] = runtime_name
        update_account_record(phone_key, patch)

    def _preserve_session_pending_state(self, *, phone_key: str, runtime_name: Optional[str], reason: str) -> None:
        patch = {
            "state": SESSION_PENDING_STATE,
            "workflow_state": WORKFLOW_STATE_STAGE3_PENDING,
            "preserve": True,
            "partial_reason": reason or "session_build_failed",
            "rescue_needed": False,
            "final_status": None,
        }
        if runtime_name is not None:
            patch["runtime_name"] = runtime_name
        update_account_record(phone_key, patch)

    def _load_account_json(self, path: Path) -> dict:
        try:
            payload = json.loads(path.read_text(encoding="utf-8") or "{}")
        except Exception:
            return {}
        return payload if isinstance(payload, dict) else {}
