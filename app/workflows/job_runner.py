from __future__ import annotations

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

        self.logger.info("Starting job %s (target=%s)", job.id, job.target_count)
        self.job_service.update_job(job.id, status="running", stop_reason=None)

        while True:
            job = self.job_service.get(job.id)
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

            result = self.cycle_runner.run_workflow()

            if result.status == "partial" and getattr(result, "preserve_runtime", False):
                reason = result.stop_reason or "preserved_partial_pending"
                self.job_service.update_job(job.id, status="paused", stop_reason=reason)
                self.logger.info("Job %s paused due to preserved partial runtime (reason=%s).", job.id, reason)
                print("Job paused: preserved partial account requires attention.")
                break

            # Refresh job after cycle (counters may have changed inside CycleRunner).
            job = self.job_service.get(job.id)
            if not job:
                break

            if job.completed_count >= job.target_count:
                self.job_service.update_job(job.id, status="done", stop_reason="target_reached")
                break

            if result.stop_reason in {"no_proxies", "no_balance", "no_number"}:
                self.job_service.update_job(job.id, status="stopped", stop_reason=result.stop_reason)
                self.logger.info("Job %s stopped due to %s", job.id, result.stop_reason)
                break

            if job.status in {"paused", "stopped"}:
                self.logger.info("Job %s paused/stopped externally.", job.id)
                break

            time.sleep(self.sleep_between_cycles)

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
