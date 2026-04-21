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
    PARTIAL_WORKFLOW_STATES = {"STAGE1_READY", "STAGE2_PENDING", "STAGE3_PENDING"}
    COMPLETE_WORKFLOW_STATES = {"COMPLETE"}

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
        progress_by_job = self._load_account_progress_by_job()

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
                            progress_by_job=progress_by_job,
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
                            progress_by_job=progress_by_job,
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
        progress_by_job: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        job_id = str(payload.get("id") or fallback_id or "")
        updated_raw = payload.get("updated_at")
        created_raw = payload.get("created_at")
        updated_sort = parse_iso(updated_raw) or parse_iso(created_raw)
        progress = progress_by_job.get(job_id, {})
        completed_count = int(payload.get("completed_count") or 0)
        failed_count = int(payload.get("failed_count") or 0)
        parked_partial_count = int(progress.get("parked_partial_count") or 0)
        historical_partial_count = int(payload.get("partial_count") or 0)
        partial_count = max(0, parked_partial_count)
        stored_attempts = int(payload.get("attempts_count") or 0)
        derived_attempts = int(attempts_by_job.get(job_id) or 0)
        attempts_count = max(stored_attempts, derived_attempts)
        stored_failed_attempts = int(payload.get("failed_attempts_count") or 0)
        derived_failed_attempts = max(0, attempts_count - completed_count)
        failed_attempts_count = max(stored_failed_attempts, derived_failed_attempts)
        max_attempts_raw = payload.get("max_attempts", DEFAULT_MAX_ATTEMPTS_PER_TARGET)
        try:
            max_attempts = int(max_attempts_raw)
        except Exception:
            max_attempts = int(DEFAULT_MAX_ATTEMPTS_PER_TARGET)
        if max_attempts < MIN_MAX_ATTEMPTS_PER_TARGET:
            max_attempts = int(MIN_MAX_ATTEMPTS_PER_TARGET)
        if max_attempts > MAX_MAX_ATTEMPTS_PER_TARGET:
            max_attempts = int(MAX_MAX_ATTEMPTS_PER_TARGET)

        raw_status = str(payload.get("status") or "pending")
        raw_stop_reason = str(payload.get("stop_reason") or "-")
        phase_label = self._derive_phase_label(progress)
        ui_status = self._derive_ui_status(
            raw_status=raw_status,
            raw_stop_reason=raw_stop_reason,
            phase_label=phase_label,
        )

        return {
            "job_id": job_id,
            "name": str(payload.get("name") or "unnamed"),
            "target_count": int(payload.get("target_count") or 0),
            "max_attempts": max_attempts,
            "session_type": str(payload.get("session_type") or "both"),
            "completed_count": completed_count,
            "partial_count": partial_count,
            "historical_partial_count": historical_partial_count,
            "failed_count": failed_count,
            "attempts_count": attempts_count,
            "failed_attempts_count": failed_attempts_count,
            "retries_count": failed_attempts_count,
            "status": raw_status,
            "stop_reason": raw_stop_reason,
            "ui_status": ui_status,
            "phase_label": phase_label,
            "latest_account_state": str(progress.get("latest_workflow_state") or "").strip(),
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

    def _load_account_progress_by_job(self) -> dict[str, dict[str, Any]]:
        grouped: dict[str, dict[str, Any]] = {}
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
                workflow_state = self._resolve_workflow_state(payload)
                if not workflow_state:
                    continue
                timestamps = payload.get("timestamps") if isinstance(payload.get("timestamps"), dict) else {}
                updated_raw = (
                    payload.get("last_updated_at")
                    or timestamps.get("updated_at")
                    or payload.get("updated_at")
                    or timestamps.get("created_at")
                    or payload.get("created_at")
                )
                updated_dt = parse_iso(updated_raw)
                slot = grouped.setdefault(
                    job_id,
                    {
                        "workflow_states": set(),
                        "latest_workflow_state": "",
                        "latest_ts": None,
                        "parked_partial_count": 0,
                    },
                )
                slot["workflow_states"].add(workflow_state)
                if directory.name == "active" and workflow_state in self.PARTIAL_WORKFLOW_STATES:
                    slot["parked_partial_count"] = int(slot.get("parked_partial_count") or 0) + 1
                last_dt = slot.get("latest_ts")
                if last_dt is None or (updated_dt is not None and updated_dt >= last_dt):
                    slot["latest_ts"] = updated_dt
                    slot["latest_workflow_state"] = workflow_state
        return grouped

    def _derive_phase_label(self, progress: dict[str, Any]) -> str:
        latest_state = str(progress.get("latest_workflow_state") or "").strip().upper()
        states = {
            str(item or "").strip().upper()
            for item in (progress.get("workflow_states") or set())
            if str(item or "").strip()
        }
        state = latest_state or (next(iter(states)) if states else "")
        if state in self.COMPLETE_WORKFLOW_STATES:
            return "Phase 3 Complete"
        if state == "STAGE3_PENDING":
            return "Phase 2 Complete"
        if state in {"STAGE1_READY", "STAGE2_PENDING"}:
            return "Phase 1 Complete"
        if state == "FAILED_HARD":
            return "Failed"
        if state:
            return "Phase 1"
        return "-"

    def _resolve_workflow_state(self, payload: dict[str, Any]) -> str:
        token = str(payload.get("workflow_state") or "").strip().upper()
        if token:
            return token
        legacy_state = str(payload.get("state") or payload.get("status") or "").strip().upper()
        if not legacy_state:
            return ""
        if legacy_state in {"MYTG_PENDING", "MYTG_API_FORM_PENDING"}:
            return "STAGE1_READY"
        if legacy_state == "SESSION_PENDING":
            return "STAGE3_PENDING"
        if legacy_state == "COMPLETE":
            return "COMPLETE"
        if legacy_state in {"FAILED", "FAILED_HARD"}:
            return "FAILED_HARD"
        return "NEW"

    def _derive_ui_status(self, *, raw_status: str, raw_stop_reason: str, phase_label: str) -> str:
        status_low = str(raw_status or "").strip().lower()
        stop_low = str(raw_stop_reason or "").strip().lower()
        if status_low == "running":
            return "Running"
        if status_low == "paused":
            return "Paused"
        if status_low == "pending":
            return "Pending"
        if status_low == "stopped":
            return "Stopped"
        if status_low == "done" and stop_low == "target_reached":
            if phase_label in {"Complete", "Phase 3 Complete"}:
                return "Completed"
            if phase_label in {"Phase 1 Complete", "Phase 2 Complete"}:
                return "Deferred Pending"
            return "Deferred Pending"
        if status_low == "done":
            if phase_label in {"Complete", "Phase 3 Complete"}:
                return "Completed"
            return "Deferred Pending"
        token = str(raw_status or "").strip()
        return token.replace("_", " ").title() if token else "-"
