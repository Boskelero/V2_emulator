from __future__ import annotations

from dataclasses import dataclass
import logging
import os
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


@dataclass(frozen=True)
class JobControlResult:
    ok: bool
    message: str
    payload: dict[str, Any] | None = None


class JobControlService:
    def __init__(self):
        self._runner_lock = threading.Lock()
        self._run_thread: threading.Thread | None = None
        self._last_run_error: str | None = None

        self._logger = self._ensure_logger()
        self._job_service = JobService(self._logger.getChild("jobs"))
        self._fivesim_data = FiveSimDataService()
        self._setup_readiness = SetupReadinessService(logger=self._logger.getChild("setup_readiness"))
        self._context_ready = False
        self._context_error: str | None = None
        self._job_runner: JobRunner | None = None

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

    def _ensure_logger(self):
        logger = logging.getLogger("automation")
        if logger.handlers:
            return logger
        load_env_file()
        cfg = load_config()
        return setup_logging(cfg.logging)
