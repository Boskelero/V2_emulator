from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import threading
from typing import Any

from app.adb.client import ADBClient
from app.core.config import load_config
from app.core.env import load_env_file
from app.core.logging_config import setup_logging
from app.features.emulator.ldplayer import LDPlayerBackend
from app.features.emulator.manager import DeviceManager
from app.features.proxy import ProxyPool
from app.features.proxy.service import ProxyManager
from app.jobs.service import JobService
from app.workflows.cycle_runner import CycleRunner
from app.workflows.job_runner import JobRunner
from gui.services.fivesim_service import FiveSimDataService
from gui.services.setup_readiness_service import SetupReadinessService


ALLOWED_SESSION_TYPES = {"both", "pyrogram", "telethon"}
ACCOUNTS_ACTIVE_DIR = Path("data/accounts/active")
PHASE2_PENDING_STATES = {"MYTG_PENDING", "MYTG_API_FORM_PENDING"}
PIPELINE_ACTIVE_WORK_STATES = {"MYTG_PENDING", "MYTG_API_FORM_PENDING", "SESSION_PENDING"}
PIPELINE_VISIBLE_STATES = PIPELINE_ACTIVE_WORK_STATES | {"COMPLETE"}
COOLDOWN_SKIP_REASON_PREFIX = "mytelegram_cooldown_active:"


@dataclass(frozen=True)
class JobControlResult:
    ok: bool
    message: str
    payload: dict[str, Any] | None = None


class _DeferredPipelineParentAdapter:
    def __init__(self, *, device_manager, logger, job_service, config):
        self.device_manager = device_manager
        self.logger = logger
        self.job_service = job_service
        self.config = config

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

    def _ensure_ldplayer_serial(self, backend, instance_name: str):
        serial = self._get_any_serial(backend)
        if serial:
            return serial

        try:
            backend.launch_no_adb(instance_name, timeout=45)
        except Exception:
            pass

        instances = list(backend.list_instances())
        inst = next((i for i in instances if i.name == instance_name), None)
        port = getattr(inst, "adb_port", None)

        if port:
            try:
                before = set()
                try:
                    before = set(backend.adb.devices())
                except Exception:
                    before = set()
                serial = backend.wait_for_adb_port(before, port, timeout=90, interval=5)
                if serial:
                    backend.last_started_serial = serial
                    backend.last_started_adb_port = port
                    return serial
                backend._adb_connect_port(port)  # type: ignore[attr-defined]
                serials = backend.adb.devices()
                if serials:
                    backend.last_started_serial = serials[0]
                    backend.last_started_adb_port = port
                    return serials[0]
            except Exception:
                pass

        try:
            serials = backend.adb.devices()
            if serials:
                backend.last_started_serial = serials[0]
                backend.last_started_adb_port = port
                return serials[0]
        except Exception:
            return None
        return None


class JobControlService:
    def __init__(self):
        self._runner_lock = threading.Lock()
        self._run_thread: threading.Thread | None = None
        self._last_run_error: str | None = None
        self._last_deferred_summary: dict[str, Any] | None = None

        self._logger = self._ensure_logger()
        self._job_service = JobService(self._logger.getChild("jobs"))
        self._fivesim_data = FiveSimDataService()
        self._setup_readiness = SetupReadinessService(logger=self._logger.getChild("setup_readiness"))
        self._context_ready = False
        self._context_error: str | None = None
        self._job_runner: JobRunner | None = None
        self._config = None
        self._device_manager = None

    def create_job(self, *, name: str, target_count: int, session_type: str, max_attempts: int = 6) -> JobControlResult:
        self._reload_jobs_from_disk()
        resolved_name = str(name or "").strip() or "unnamed"
        try:
            target = int(target_count)
        except Exception:
            return JobControlResult(ok=False, message="Target count must be a number.")
        if target < 1:
            return JobControlResult(ok=False, message="Target count must be at least 1.")
        try:
            resolved_max_attempts = int(max_attempts)
        except Exception:
            return JobControlResult(ok=False, message="Max attempts must be a number.")
        if resolved_max_attempts < 1 or resolved_max_attempts > 15:
            return JobControlResult(ok=False, message="Max attempts must be between 1 and 15.")

        session = str(session_type or "").strip().lower() or "both"
        if session not in ALLOWED_SESSION_TYPES:
            return JobControlResult(
                ok=False,
                message="Session type must be one of: both, pyrogram, telethon.",
            )

        job = self._job_service.create_job(
            resolved_name,
            target_count=target,
            session_type=session,
            max_attempts=resolved_max_attempts,
            make_current=True,
        )
        return JobControlResult(
            ok=True,
            message=f"Created job {job.id}.",
            payload={"job_id": job.id},
        )

    def set_active_job(self, job_id: str) -> JobControlResult:
        self._reload_jobs_from_disk()
        job_id = str(job_id or "").strip()
        if not job_id:
            return JobControlResult(ok=False, message="Job ID is required.")
        if not self._job_service.set_current_job(job_id):
            return JobControlResult(ok=False, message="Failed to set active job.")
        return JobControlResult(ok=True, message=f"Active job set to {job_id}.")

    def run_job(self, *, job_id: str | None = None) -> JobControlResult:
        with self._runner_lock:
            self._reload_jobs_from_disk()
            if self._is_thread_running():
                return JobControlResult(ok=False, message="A job is already running.")
            if self.any_running_job_on_disk():
                return JobControlResult(ok=False, message="A job is already running.")

            if job_id:
                set_result = self.set_active_job(job_id)
                if not set_result.ok:
                    return set_result

            current = self._job_service.get_current_job()
            if not current:
                return JobControlResult(ok=False, message="No active job selected.")

            if current.status == "running":
                return JobControlResult(ok=False, message="A job is already running.")

            setup_report = self._setup_readiness.run()
            if not setup_report.ready:
                return JobControlResult(ok=False, message=setup_report.to_run_block_message())

            country_guard = self._fivesim_data.country_proxy_guard_report_from_config(
                require_http=self._workflow_requires_http_proxy()
            )
            if not country_guard.ready:
                return JobControlResult(ok=False, message=country_guard.to_run_block_message())

            context_result = self._ensure_runner_context()
            if not context_result.ok:
                return context_result

            self._last_run_error = None
            self._run_thread = threading.Thread(
                target=self._run_active_job_worker,
                name=f"gui-job-runner-{current.id[:8]}",
                daemon=True,
            )
            self._run_thread.start()
            return JobControlResult(ok=True, message=f"Started job {current.id}.")

    def run_deferred_pipeline(self, *, job_id: str | None = None, mode: str = "visible") -> JobControlResult:
        with self._runner_lock:
            self._reload_jobs_from_disk()
            if self._is_thread_running():
                return JobControlResult(ok=False, message="A workflow is already running.")
            if self.any_running_job_on_disk():
                return JobControlResult(ok=False, message="A job is already running.")

            if job_id:
                set_result = self.set_active_job(job_id)
                if not set_result.ok:
                    return set_result

            context_result = self._ensure_runner_context()
            if not context_result.ok:
                return context_result

            current = self._job_service.get_current_job()
            selected_job_id = str(current.id) if current else "-"
            run_mode = "visible" if str(mode or "").strip().lower() == "visible" else "headless"

            self._last_run_error = None
            self._last_deferred_summary = None
            self._logger.info("gui_deferred_pipeline_triggered job_id=%s", selected_job_id)

            self._run_thread = threading.Thread(
                target=self._run_deferred_pipeline_worker,
                kwargs={"mode": run_mode},
                name=f"gui-deferred-pipeline-{selected_job_id[:8]}",
                daemon=True,
            )
            self._run_thread.start()
            return JobControlResult(ok=True, message="Started deferred pipeline.")

    def pause_active_job(self) -> JobControlResult:
        self._reload_jobs_from_disk()
        job = self._job_service.get_current_job()
        if not job:
            return JobControlResult(ok=False, message="No active job to pause.")
        self._job_service.update_job(job.id, status="paused", stop_reason="manual_gui")
        return JobControlResult(ok=True, message="Pause signal sent.")

    def delete_job(self, job_id: str) -> JobControlResult:
        self._reload_jobs_from_disk()
        job_id = str(job_id or "").strip()
        if not job_id:
            return JobControlResult(ok=False, message="Job ID is required.")

        job = self._job_service.get(job_id)
        if not job:
            return JobControlResult(ok=False, message="Selected job was not found.")

        if str(job.status or "").lower() == "running" or (
            self._is_thread_running() and self._job_service.current_job_id == job_id
        ):
            return JobControlResult(ok=False, message="Cannot delete a running job.")

        if not self._job_service.delete_job(job_id):
            return JobControlResult(ok=False, message="Failed to delete selected job.")

        return JobControlResult(ok=True, message=f"Deleted job {job_id}.")

    def is_running(self) -> bool:
        return self._is_thread_running() or self.any_running_job_on_disk()

    def any_running_job_on_disk(self) -> bool:
        self._reload_jobs_from_disk()
        for job in self._job_service.list_jobs():
            if str(getattr(job, "status", "")).lower() == "running":
                return True
        return False

    def active_job(self):
        self._reload_jobs_from_disk()
        return self._job_service.get_current_job()

    def job_by_id(self, job_id: str):
        self._reload_jobs_from_disk()
        return self._job_service.get(str(job_id or "").strip())

    def last_run_error(self) -> str | None:
        return self._last_run_error

    def last_deferred_summary(self) -> dict[str, Any] | None:
        return dict(self._last_deferred_summary) if isinstance(self._last_deferred_summary, dict) else None

    def _run_active_job_worker(self) -> None:
        try:
            assert self._job_runner is not None
            self._job_runner.run_active_job()
        except Exception as exc:
            self._last_run_error = str(exc)
            self._logger.getChild("job_runner").exception("GUI job run failed: %s", exc)
        finally:
            with self._runner_lock:
                self._run_thread = None

    def _run_deferred_pipeline_worker(self, *, mode: str) -> None:
        try:
            from app.workflows.deferred_pipeline_runner import run_deferred_phase2_phase3_pipeline

            parent_adapter = self._build_deferred_pipeline_parent_adapter()
            if parent_adapter is None:
                raise RuntimeError("Deferred pipeline context is unavailable.")

            before_pipeline_accounts = self._snapshot_pipeline_accounts()
            summary = run_deferred_phase2_phase3_pipeline(parent_adapter, mode=mode)
            after_pipeline_accounts = self._snapshot_pipeline_accounts()
            inferred_cooldown = self._infer_cooldown_skips(
                before_snapshot=before_pipeline_accounts,
                after_snapshot=after_pipeline_accounts,
            )
            reported_skipped_cooldown = int(getattr(summary, "skipped_cooldown", 0) or 0)
            skipped_cooldown = (
                reported_skipped_cooldown
                if reported_skipped_cooldown > 0
                else int(inferred_cooldown.get("count", 0) or 0)
            )
            selected = int(getattr(summary, "selected", 0) or 0)
            skipped_complete = int(getattr(summary, "skipped_complete", 0) or 0)
            completed = int(getattr(summary, "completed", 0) or 0)
            eligible_work = max(0, selected - skipped_complete)
            no_eligible_accounts = eligible_work == 0
            failed_accounts = max(0, eligible_work - completed - skipped_cooldown)
            last_failed_reason = self._derive_last_failed_reason(
                before_snapshot=before_pipeline_accounts,
                after_snapshot=after_pipeline_accounts,
                cooldown_phone_keys=set(inferred_cooldown.get("phone_keys", []) or []),
            )
            self._last_deferred_summary = {
                "selected": selected,
                "phase2_attempted": int(getattr(summary, "phase2_attempted", 0) or 0),
                "phase2_succeeded": int(getattr(summary, "phase2_succeeded", 0) or 0),
                "phase3_attempted": int(getattr(summary, "phase3_attempted", 0) or 0),
                "phase3_succeeded": int(getattr(summary, "phase3_succeeded", 0) or 0),
                "completed": completed,
                "skipped_complete": skipped_complete,
                "skipped_cooldown": skipped_cooldown,
                "failed_accounts": failed_accounts,
                "no_eligible_accounts": no_eligible_accounts,
                "last_failed_reason": last_failed_reason,
                "cooldown_skipped_phone_keys": list(inferred_cooldown.get("phone_keys", []) or []),
                "cooldown_next_retry_at": str(inferred_cooldown.get("next_retry_at") or "").strip(),
            }
            self._logger.info(
                "gui_deferred_pipeline_finished completed=%s phase2_succeeded=%s phase3_succeeded=%s skipped_cooldown=%s failed_accounts=%s no_eligible_accounts=%s",
                self._last_deferred_summary["completed"],
                self._last_deferred_summary["phase2_succeeded"],
                self._last_deferred_summary["phase3_succeeded"],
                self._last_deferred_summary["skipped_cooldown"],
                self._last_deferred_summary["failed_accounts"],
                self._last_deferred_summary["no_eligible_accounts"],
            )
        except Exception as exc:
            self._last_run_error = str(exc)
            self._logger.getChild("deferred_pipeline").exception("GUI deferred pipeline failed: %s", exc)
        finally:
            with self._runner_lock:
                self._run_thread = None

    def _snapshot_pipeline_accounts(self) -> dict[str, dict[str, str]]:
        snapshot: dict[str, dict[str, str]] = {}
        if not ACCOUNTS_ACTIVE_DIR.exists():
            return snapshot
        for path in ACCOUNTS_ACTIVE_DIR.glob("*.json"):
            data = self._read_account_json(path)
            if not data:
                continue
            phone_key = str(data.get("phone_key") or "").strip()
            if not phone_key:
                continue
            state = str(data.get("state") or "").strip()
            if state not in PIPELINE_VISIBLE_STATES:
                continue
            partial_reason = str(data.get("partial_reason") or "").strip()
            final_status = str(data.get("final_status") or "").strip()
            my_telegram = data.get("my_telegram") if isinstance(data.get("my_telegram"), dict) else {}
            next_allowed = str((my_telegram or {}).get("next_allowed_mytg_attempt_at") or "").strip()
            snapshot[phone_key] = {
                "state": state,
                "partial_reason": partial_reason,
                "partial_reason_norm": partial_reason.lower(),
                "final_status": final_status,
                "next_allowed_mytg_attempt_at": next_allowed,
            }
        return snapshot

    def _infer_cooldown_skips(
        self,
        *,
        before_snapshot: dict[str, dict[str, str]],
        after_snapshot: dict[str, dict[str, str]],
    ) -> dict[str, Any]:
        skipped_phone_keys: list[str] = []
        retry_candidates: list[str] = []
        for phone_key in sorted(before_snapshot.keys()):
            after = after_snapshot.get(phone_key)
            if not after:
                continue
            partial_reason = str(after.get("partial_reason_norm") or after.get("partial_reason") or "").strip().lower()
            if not partial_reason.startswith(COOLDOWN_SKIP_REASON_PREFIX):
                continue
            skipped_phone_keys.append(phone_key)
            next_allowed = str(after.get("next_allowed_mytg_attempt_at") or "").strip()
            if next_allowed:
                retry_candidates.append(next_allowed)
        return {
            "count": len(skipped_phone_keys),
            "phone_keys": skipped_phone_keys,
            "next_retry_at": self._pick_earliest_timestamp(retry_candidates),
        }

    def _derive_last_failed_reason(
        self,
        *,
        before_snapshot: dict[str, dict[str, str]],
        after_snapshot: dict[str, dict[str, str]],
        cooldown_phone_keys: set[str],
    ) -> str:
        for phone_key in sorted(before_snapshot.keys()):
            before = before_snapshot.get(phone_key) or {}
            if str(before.get("state") or "").strip() not in PIPELINE_ACTIVE_WORK_STATES:
                continue
            if phone_key in cooldown_phone_keys:
                continue
            after = after_snapshot.get(phone_key) or {}
            if str(after.get("state") or "").strip() == "COMPLETE":
                continue
            for token in (
                str(after.get("partial_reason") or "").strip(),
                str(after.get("final_status") or "").strip(),
                str(before.get("partial_reason") or "").strip(),
            ):
                if token and token != "-":
                    return token
        return ""

    def _read_account_json(self, path: Path) -> dict[str, Any]:
        try:
            payload = json.loads(path.read_text(encoding="utf-8") or "{}")
        except Exception:
            return {}
        return payload if isinstance(payload, dict) else {}

    def _pick_earliest_timestamp(self, candidates: list[str]) -> str | None:
        earliest: datetime | None = None
        for raw in candidates:
            parsed = self._parse_utc_datetime(raw)
            if not parsed:
                continue
            if earliest is None or parsed < earliest:
                earliest = parsed
        if earliest is None:
            return None
        return earliest.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

    def _parse_utc_datetime(self, raw: str | None) -> datetime | None:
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

    def _ensure_runner_context(self) -> JobControlResult:
        if self._context_ready and self._job_runner is not None:
            return JobControlResult(ok=True, message="ready")

        try:
            load_env_file()
            cfg = load_config()

            adb_client = ADBClient(cfg.adb, self._logger.getChild("adb"))
            ld_backend = LDPlayerBackend(adb_client, cfg.ldplayer, self._logger.getChild("ldplayer"))
            device_manager = DeviceManager({"ldplayer": ld_backend}, self._logger.getChild("devices"))

            proxy_pool = ProxyPool()
            proxy_manager = ProxyManager(proxy_pool, self._logger.getChild("proxy"))
            template_name = os.getenv("LDPLAYER_TEMPLATE", "LDPlayer_template")

            cycle_runner = CycleRunner(
                self._job_service,
                device_manager,
                proxy_manager,
                self._logger,
                template_name,
            )
            self._job_runner = JobRunner(
                job_service=self._job_service,
                cycle_runner=cycle_runner,
                logger=self._logger.getChild("job_runner"),
            )
            self._config = cfg
            self._device_manager = device_manager
            self._context_ready = True
            self._context_error = None
            return JobControlResult(ok=True, message="ready")
        except Exception as exc:
            self._context_error = f"Runtime setup failed: {exc}"
            return JobControlResult(ok=False, message=self._context_error)

    def _is_thread_running(self) -> bool:
        return self._run_thread is not None and self._run_thread.is_alive()

    def _reload_jobs_from_disk(self) -> None:
        try:
            self._job_service._load_from_disk()  # type: ignore[attr-defined]
        except Exception:
            pass

    def _workflow_requires_http_proxy(self) -> bool:
        # Current workflow includes proxied my.telegram browser flow.
        return True

    def _build_deferred_pipeline_parent_adapter(self) -> _DeferredPipelineParentAdapter | None:
        runner = self._job_runner
        cycle_runner = getattr(runner, "cycle_runner", None) if runner is not None else None
        device_manager = getattr(cycle_runner, "device_manager", None) if cycle_runner is not None else None
        if device_manager is None:
            device_manager = self._device_manager
        config = self._config
        if device_manager is None or config is None:
            return None
        return _DeferredPipelineParentAdapter(
            device_manager=device_manager,
            logger=self._logger.getChild("deferred_pipeline"),
            job_service=self._job_service,
            config=config,
        )

    def _ensure_logger(self):
        logger = logging.getLogger("automation")
        if logger.handlers:
            return logger
        load_env_file()
        cfg = load_config()
        return setup_logging(cfg.logging)
