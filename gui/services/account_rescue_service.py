from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import logging

from app.features.fivesim.storage import set_current_account
from app.workflows.rescue_cli import PARTIAL_STATES, RescueMenu
from gui.services.common import fmt_dt, parse_iso, project_path, read_json
from gui.services.job_control_service import JobControlService


RESCUABLE_STATES = set(PARTIAL_STATES)
ACCOUNTS_ACTIVE_DIR = project_path("data/accounts/active")
ACCOUNTS_SUCCESS_DIR = project_path("data/accounts/success")
ACCOUNTS_FAILED_DIR = project_path("data/accounts/failed")


@dataclass(frozen=True)
class RescueCandidate:
    phone_key: str
    job_id: str
    state: str
    partial_reason: str
    runtime_name: str
    cooldown_until: str
    cooldown_ready: bool
    rescue_needed: bool
    updated_at: str
    source_path: str


@dataclass(frozen=True)
class RescueActionResult:
    ok: bool
    message: str
    phone_key: str = ""
    state_after: str = ""
    partial_reason_after: str = ""
    still_partial: bool = False
    completed: bool = False


class _RescueParentAdapter:
    def __init__(self, *, device_manager, logger):
        self.device_manager = device_manager
        self.logger = logger

    def _get_any_serial(self, backend):
        serial = getattr(backend, "last_started_serial", None)
        if serial:
            return serial
        port = getattr(backend, "last_started_adb_port", None)
        if port and hasattr(backend, "_adb_connect_port"):
            try:
                backend._adb_connect_port(port)  # type: ignore[attr-defined]
            except Exception:
                pass
        try:
            devices = backend.adb.devices()
            return devices[0] if devices else None
        except Exception:
            return None


class AccountRescueService:
    def __init__(self, job_control: JobControlService | None = None):
        self.job_control = job_control or JobControlService()
        base_logger = getattr(self.job_control, "_logger", logging.getLogger("automation"))
        self.logger = base_logger.getChild("gui.account_rescue")

    def list_partial_accounts(self, *, job_id: str | None = None) -> list[RescueCandidate]:
        selected_job_id = str(job_id or "").strip()
        items: list[tuple[datetime, RescueCandidate]] = []
        if not ACCOUNTS_ACTIVE_DIR.exists():
            return []

        for path in ACCOUNTS_ACTIVE_DIR.glob("*.json"):
            payload = read_json(path)
            if not isinstance(payload, dict):
                continue

            state = str(payload.get("state") or "").strip()
            rescue_needed = bool(payload.get("rescue_needed"))
            if not self._is_rescuable(state=state, rescue_needed=rescue_needed):
                continue

            row_job_id = str(payload.get("job_id") or "").strip()
            if selected_job_id and row_job_id != selected_job_id:
                continue

            phone_key = str(payload.get("phone_key") or "").strip()
            if not phone_key:
                continue

            mt = payload.get("my_telegram") if isinstance(payload.get("my_telegram"), dict) else {}
            cooldown_until = str((mt or {}).get("cooldown_until") or "").strip()
            cooldown_ready = self._is_cooldown_ready(cooldown_until)

            updated_raw = payload.get("last_updated_at")
            if not updated_raw and isinstance(payload.get("timestamps"), dict):
                updated_raw = payload["timestamps"].get("updated_at")
            updated_sort = parse_iso(updated_raw) or datetime.min.replace(tzinfo=timezone.utc)

            candidate = RescueCandidate(
                phone_key=phone_key,
                job_id=row_job_id,
                state=state or "-",
                partial_reason=str(payload.get("partial_reason") or "-"),
                runtime_name=str(payload.get("runtime_name") or "").strip(),
                cooldown_until=cooldown_until,
                cooldown_ready=cooldown_ready,
                rescue_needed=rescue_needed,
                updated_at=fmt_dt(updated_raw),
                source_path=str(path),
            )
            items.append((updated_sort, candidate))

        items.sort(key=lambda pair: (pair[1].cooldown_ready, pair[0]), reverse=True)
        return [candidate for _, candidate in items]

    def retry_remaining_steps(
        self,
        *,
        phone_key: str,
        force: bool = False,
        mode: str = "headless",
    ) -> RescueActionResult:
        resolved_phone_key = str(phone_key or "").strip()
        if not resolved_phone_key:
            return RescueActionResult(ok=False, message="Account phone key is required.")
        rescue_mode = "visible" if str(mode or "").strip().lower() == "visible" else "headless"

        path = ACCOUNTS_ACTIVE_DIR / f"{resolved_phone_key}.json"
        payload = read_json(path)
        if not isinstance(payload, dict):
            return RescueActionResult(ok=False, message="Selected account is not in active accounts.")

        state = str(payload.get("state") or "").strip()
        rescue_needed = bool(payload.get("rescue_needed"))
        if not self._is_rescuable(state=state, rescue_needed=rescue_needed):
            return RescueActionResult(ok=False, message=f"Account is not eligible for rescue (state={state or '-'}).")

        runtime_name = str(payload.get("runtime_name") or "").strip()
        if not runtime_name:
            return RescueActionResult(ok=False, message="Cannot rescue account: runtime_name is missing.")

        mt = payload.get("my_telegram") if isinstance(payload.get("my_telegram"), dict) else {}
        cooldown_until = str((mt or {}).get("cooldown_until") or "").strip()
        if not force and not self._is_cooldown_ready(cooldown_until):
            local_until = self._format_cooldown_local(cooldown_until)
            remaining = self._format_cooldown_remaining(cooldown_until)
            suffix = f" ({remaining})" if remaining else ""
            return RescueActionResult(
                ok=False,
                message=f"Account is in cooldown until {local_until} (local time){suffix}.",
                phone_key=resolved_phone_key,
            )

        context_result = self.job_control._ensure_runner_context()  # type: ignore[attr-defined]
        if not context_result.ok:
            return RescueActionResult(ok=False, message=context_result.message, phone_key=resolved_phone_key)

        parent_adapter = self._build_parent_adapter()
        if parent_adapter is None:
            return RescueActionResult(ok=False, message="Rescue context is unavailable.", phone_key=resolved_phone_key)

        backend = parent_adapter.device_manager.backends.get("ldplayer")
        if not backend:
            return RescueActionResult(ok=False, message="LDPlayer backend unavailable.", phone_key=resolved_phone_key)

        runtime_state = self._runtime_state(backend, runtime_name)
        if runtime_state is None:
            return RescueActionResult(
                ok=False,
                message=f"Preserved runtime is missing: {runtime_name}",
                phone_key=resolved_phone_key,
            )

        if runtime_state != "running":
            started = backend.start(runtime_name)
            if not started:
                return RescueActionResult(
                    ok=False,
                    message=f"Failed to start preserved runtime: {runtime_name}",
                    phone_key=resolved_phone_key,
                )

        serial = parent_adapter._get_any_serial(backend) or getattr(backend, "last_started_serial", None)
        if not serial:
            return RescueActionResult(ok=False, message="No ADB serial available for rescue.", phone_key=resolved_phone_key)

        try:
            set_current_account(resolved_phone_key, path)
        except Exception as exc:
            return RescueActionResult(
                ok=False,
                message=f"Failed to align current account context: {exc}",
                phone_key=resolved_phone_key,
            )

        rescue_menu = RescueMenu(parent_adapter)
        rescue_menu._retry_account(
            payload,
            force=force,
            rescue_mode=rescue_mode,
        )  # Reuse existing rescue state machine/handlers.

        return self._build_post_retry_result(resolved_phone_key)

    def _build_parent_adapter(self) -> _RescueParentAdapter | None:
        runner = getattr(self.job_control, "_job_runner", None)
        cycle_runner = getattr(runner, "cycle_runner", None)
        device_manager = getattr(cycle_runner, "device_manager", None)
        if device_manager is None:
            return None
        return _RescueParentAdapter(device_manager=device_manager, logger=self.logger.getChild("runtime"))

    def _runtime_state(self, backend, runtime_name: str) -> str | None:
        wanted = str(runtime_name or "").strip().lower()
        if not wanted:
            return None
        try:
            instances = list(backend.list_instances())
        except Exception:
            return None
        for instance in instances:
            name = str(getattr(instance, "name", "") or "").strip().lower()
            if name != wanted:
                continue
            return str(getattr(instance, "state", "") or "").strip().lower() or "unknown"
        return None

    def _build_post_retry_result(self, phone_key: str) -> RescueActionResult:
        active_path = ACCOUNTS_ACTIVE_DIR / f"{phone_key}.json"
        success_path = ACCOUNTS_SUCCESS_DIR / f"{phone_key}.json"
        failed_path = ACCOUNTS_FAILED_DIR / f"{phone_key}.json"

        if success_path.exists() and not active_path.exists():
            return RescueActionResult(
                ok=True,
                message=f"Account {phone_key} completed successfully.",
                phone_key=phone_key,
                state_after="COMPLETE",
                completed=True,
                still_partial=False,
            )
        if failed_path.exists() and not active_path.exists():
            return RescueActionResult(
                ok=False,
                message=f"Account {phone_key} moved to failed bucket.",
                phone_key=phone_key,
                state_after="FAILED",
                completed=False,
                still_partial=False,
            )

        payload = read_json(active_path)
        if not isinstance(payload, dict):
            return RescueActionResult(
                ok=False,
                message=f"Rescue finished but account {phone_key} could not be reloaded.",
                phone_key=phone_key,
            )

        state_after = str(payload.get("state") or "").strip()
        partial_reason_after = str(payload.get("partial_reason") or "").strip()
        rescue_needed_after = bool(payload.get("rescue_needed"))
        still_partial = rescue_needed_after or state_after in RESCUABLE_STATES
        completed = state_after == "COMPLETE" and not still_partial

        if completed:
            message = f"Account {phone_key} completed successfully."
        elif still_partial:
            reason_text = partial_reason_after or "pending"
            message = f"Account {phone_key} is still partial ({state_after or '-'}): {reason_text}"
        else:
            message = f"Rescue step completed for {phone_key}. Current state: {state_after or '-'}"

        return RescueActionResult(
            ok=True,
            message=message,
            phone_key=phone_key,
            state_after=state_after,
            partial_reason_after=partial_reason_after,
            still_partial=still_partial,
            completed=completed,
        )

    def _is_rescuable(self, *, state: str, rescue_needed: bool) -> bool:
        return bool(rescue_needed or state in RESCUABLE_STATES)

    def _is_cooldown_ready(self, cooldown_until: str) -> bool:
        text = str(cooldown_until or "").strip()
        if not text:
            return True
        dt = parse_iso(text)
        if not dt:
            return True
        return dt <= datetime.now(timezone.utc)

    def _format_cooldown_local(self, cooldown_until: str) -> str:
        text = str(cooldown_until or "").strip()
        if not text:
            return "-"
        dt = parse_iso(text)
        if not dt:
            return text
        return dt.astimezone().strftime("%Y-%m-%d %H:%M")

    def _format_cooldown_remaining(self, cooldown_until: str) -> str:
        dt = parse_iso(cooldown_until)
        if not dt:
            return ""
        delta = dt - datetime.now(timezone.utc)
        seconds = int(delta.total_seconds())
        if seconds <= 0:
            return "about 0m remaining"
        minutes = (seconds + 59) // 60
        hours = minutes // 60
        rem_minutes = minutes % 60
        if hours and rem_minutes:
            return f"about {hours}h {rem_minutes}m remaining"
        if hours:
            return f"about {hours}h remaining"
        return f"about {rem_minutes}m remaining"
