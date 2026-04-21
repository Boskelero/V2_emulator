from __future__ import annotations

from datetime import datetime
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import time
from typing import Optional


class JobRunner:
    """Runs the active job by repeatedly executing CycleRunner until target or stop condition."""

    def __init__(self, *, job_service, cycle_runner, logger, sleep_between_cycles: float = 1.0):
        self.job_service = job_service
        self.cycle_runner = cycle_runner
        self.logger = logger
        self.sleep_between_cycles = sleep_between_cycles

    # Public API ---------------------------------------------------------
    def run_active_job(self) -> None:
        job = self.job_service.get_current_job()
        if not job:
            print("No active job selected.")
            return
        job_id = job.id

        handler = self._attach_job_log_handler(job_id)
        started_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.logger.info("=== JOB START ===")
        self.logger.info(
            "job_id=%s name=%s target=%s session=%s started_at=%s",
            job_id,
            job.name,
            job.target_count,
            job.session_type,
            started_at,
        )
        try:
            self.logger.info("Starting job %s (target=%s)", job_id, job.target_count)
            self.job_service.update_job(job_id, status="running", stop_reason=None)

            while True:
                job = self.job_service.get(job_id)
                if not job:
                    self.logger.warning("Active job disappeared; stopping.")
                    break
                if job.status in {"paused", "stopped", "done"}:
                    self.logger.info("Job status is %s; stopping loop.", job.status)
                    break
                if job.completed_count >= job.target_count:
                    self.job_service.update_job(job.id, status="done", stop_reason="target_reached")
                    self.logger.info("Job %s reached target (%s).", job.id, job.target_count)
                    break

                target_count = max(1, int(getattr(job, "target_count", 1) or 1))
                max_attempts_per_target = max(1, int(getattr(job, "max_attempts", 1) or 1))
                max_total_attempts = max_attempts_per_target * target_count
                attempts_count = int(getattr(job, "attempts_count", 0) or 0)
                if attempts_count >= max_total_attempts:
                    self.job_service.update_job(job.id, status="stopped", stop_reason="max_attempts_reached")
                    self.logger.info(
                        "Job %s stopped: max_attempts_reached attempts=%s cap=%s",
                        job.id,
                        attempts_count,
                        max_total_attempts,
                    )
                    break

                self.logger.info(
                    "next_record_cycle_start job_id=%s target_progress=%s/%s attempts=%s/%s",
                    job.id,
                    job.completed_count,
                    job.target_count,
                    attempts_count,
                    max_total_attempts,
                )

                result = self.cycle_runner.run_workflow()

                # Refresh job after cycle (counters may have changed inside CycleRunner).
                job = self.job_service.get(job.id)
                if not job:
                    break

                if job.completed_count >= job.target_count:
                    if str(getattr(result, "reason", "") or "").strip() == "stage1_ready_parked_for_later":
                        self.logger.info(
                            "job_target_reached_with_parked_stage1 target=%s",
                            job.target_count,
                        )
                    self.job_service.update_job(job.id, status="done", stop_reason="target_reached")
                    break

                if result.stop_reason in {"no_proxies", "no_balance", "no_number", "no_ldplayer_backend"}:
                    self.job_service.update_job(job.id, status="stopped", stop_reason=result.stop_reason)
                    self.logger.info("Job %s stopped due to %s", job.id, result.stop_reason)
                    break

                if job.status in {"paused", "stopped"}:
                    self.logger.info("Job %s paused/stopped externally.", job.id)
                    break

                time.sleep(self.sleep_between_cycles)
        finally:
            final_job = self.job_service.get(job_id)
            ended_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if final_job:
                self.logger.info(
                    "job_id=%s status=%s completed=%s partial=%s failed=%s stop_reason=%s ended_at=%s",
                    final_job.id,
                    final_job.status,
                    final_job.completed_count,
                    final_job.partial_count,
                    final_job.failed_count,
                    final_job.stop_reason or "-",
                    ended_at,
                )
            else:
                self.logger.info("job_id=%s status=unknown ended_at=%s", job_id, ended_at)
            self.logger.info("=== JOB END ===")
            self._detach_job_log_handler(handler)

    def pause_active_job(self, reason: Optional[str] = None) -> None:
        job = self.job_service.get_current_job()
        if not job:
            print("No active job to pause.")
            return
        self.job_service.update_job(job.id, status="paused", stop_reason=reason or "manual")
        self.logger.info("Paused job %s", job.id)

    def show_active_job(self) -> None:
        job = self.job_service.get_current_job()
        if not job:
            print("No active job.")
            return
        self._print_job(job)

    # Internal -----------------------------------------------------------
    def _print_job(self, job) -> None:
        short = job.id.split("-")[0]
        print(
            f"Active job: {short} | {job.name} | target={job.target_count} | "
            f"session={job.session_type} | completed={job.completed_count} | "
            f"partial={job.partial_count} | failed={job.failed_count} | "
            f"status={job.status} | stop={job.stop_reason or '-'}"
        )

    def _attach_job_log_handler(self, job_id: str):
        Path("logs/jobs").mkdir(parents=True, exist_ok=True)
        job_log_path = Path("logs/jobs") / f"{job_id}.log"

        formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        handler = RotatingFileHandler(
            job_log_path,
            maxBytes=5_000_000,
            backupCount=3,
            encoding="utf-8",
        )
        handler.setFormatter(formatter)

        root_logger = logging.getLogger("automation")
        root_logger.addHandler(handler)
        return handler

    def _detach_job_log_handler(self, handler) -> None:
        if handler is None:
            return
        root_logger = logging.getLogger("automation")
        try:
            root_logger.removeHandler(handler)
        except Exception:
            pass
        try:
            handler.close()
        except Exception:
            pass
