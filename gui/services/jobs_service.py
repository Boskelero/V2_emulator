from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from app.core.config import (
    DEFAULT_MAX_ATTEMPTS_PER_TARGET,
    MAX_MAX_ATTEMPTS_PER_TARGET,
    MIN_MAX_ATTEMPTS_PER_TARGET,
)
from gui.services.common import fmt_dt, parse_iso, project_path, read_json


class JobsDataService:
    ACCOUNT_BUCKETS = ("active", "success", "failed")

    def __init__(self):
        self.jobs_path = project_path("data/runtime/jobs.json")
        self.current_job_path = project_path("data/runtime/current_job.json")
        accounts_base = project_path("data/accounts")
        self.account_dirs: tuple[Path, ...] = tuple(accounts_base / bucket for bucket in self.ACCOUNT_BUCKETS)

    def load_jobs(self) -> list[dict[str, Any]]:
        jobs_data = read_json(self.jobs_path) or {}
        pointer = read_json(self.current_job_path) or {}
        current_job_id = pointer.get("job_id") if isinstance(pointer, dict) else None
        attempts_by_job = self._load_attempt_counts_by_job()

        jobs_block: Any = {}
        if isinstance(jobs_data, dict):
            jobs_block = jobs_data.get("jobs", {})
        elif isinstance(jobs_data, list):
            jobs_block = jobs_data

        rows: list[dict[str, Any]] = []
        if isinstance(jobs_block, dict):
            for job_id, payload in jobs_block.items():
                if isinstance(payload, dict):
                    rows.append(
                        self._to_row(
                            payload,
                            fallback_id=str(job_id),
                            current_job_id=current_job_id,
                            attempts_by_job=attempts_by_job,
                        )
                    )
        elif isinstance(jobs_block, list):
            for payload in jobs_block:
                if isinstance(payload, dict):
                    rows.append(
                        self._to_row(
                            payload,
                            fallback_id="",
                            current_job_id=current_job_id,
                            attempts_by_job=attempts_by_job,
                        )
                    )

        rows.sort(key=lambda item: item.get("updated_sort") or datetime.min, reverse=True)
        return rows

    def stats(self) -> dict[str, int]:
        jobs = self.load_jobs()
        stats = {
            "total": len(jobs),
            "pending": 0,
            "running": 0,
            "paused": 0,
            "done": 0,
            "stopped": 0,
        }
        for row in jobs:
            status = str(row.get("status") or "").strip().lower()
            if status in stats:
                stats[status] += 1
        return stats

    def _to_row(
        self,
        payload: dict[str, Any],
        *,
        fallback_id: str,
        current_job_id: str | None,
        attempts_by_job: dict[str, int],
    ) -> dict[str, Any]:
        job_id = str(payload.get("id") or fallback_id or "")
        updated_raw = payload.get("updated_at")
        created_raw = payload.get("created_at")
        updated_sort = parse_iso(updated_raw) or parse_iso(created_raw)
        completed_count = int(payload.get("completed_count") or 0)
        failed_count = int(payload.get("failed_count") or 0)
        stored_attempts = int(payload.get("attempts_count") or 0)
        derived_attempts = int(attempts_by_job.get(job_id) or 0)
        attempts_count = max(stored_attempts, derived_attempts)
        retries_count = max(0, attempts_count - completed_count - failed_count)
        max_attempts_raw = payload.get("max_attempts", DEFAULT_MAX_ATTEMPTS_PER_TARGET)
        try:
            max_attempts = int(max_attempts_raw)
        except Exception:
            max_attempts = int(DEFAULT_MAX_ATTEMPTS_PER_TARGET)
        if max_attempts < MIN_MAX_ATTEMPTS_PER_TARGET:
            max_attempts = int(MIN_MAX_ATTEMPTS_PER_TARGET)
        if max_attempts > MAX_MAX_ATTEMPTS_PER_TARGET:
            max_attempts = int(MAX_MAX_ATTEMPTS_PER_TARGET)

        return {
            "job_id": job_id,
            "name": str(payload.get("name") or "unnamed"),
            "target_count": int(payload.get("target_count") or 0),
            "max_attempts": max_attempts,
            "session_type": str(payload.get("session_type") or "both"),
            "completed_count": completed_count,
            "partial_count": int(payload.get("partial_count") or 0),
            "failed_count": failed_count,
            "attempts_count": attempts_count,
            "retries_count": retries_count,
            "status": str(payload.get("status") or "pending"),
            "stop_reason": str(payload.get("stop_reason") or "-"),
            "created_at": fmt_dt(created_raw),
            "updated_at": fmt_dt(updated_raw),
            "is_current": bool(current_job_id and job_id == current_job_id),
            "updated_sort": updated_sort,
        }

    def _load_attempt_counts_by_job(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for directory in self.account_dirs:
            if not directory.exists():
                continue
            for path in directory.glob("*.json"):
                payload = read_json(path)
                if not isinstance(payload, dict):
                    continue
                job_id = str(payload.get("job_id") or "").strip()
                if not job_id:
                    continue
                counts[job_id] = counts.get(job_id, 0) + 1
        return counts
