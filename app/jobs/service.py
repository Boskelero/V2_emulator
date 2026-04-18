from __future__ import annotations

import json
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional, Dict, Any

from app.jobs.models import Job

JOBS_PATH = Path("data/runtime/jobs.json")
CURRENT_JOB_PATH = Path("data/runtime/current_job.json")


class JobService:
    """Creates and tracks jobs."""

    def __init__(self, logger):
        self.logger = logger
        self.jobs: dict[str, Job] = {}
        self.current_job_id: str | None = None
        self._load_from_disk()

    def create_job(
        self,
        name: str,
        *,
        target_count: int = 1,
        session_type: str = "both",
        max_attempts: int = 6,
        make_current: bool = True,
    ) -> Job:
        try:
            resolved_max_attempts = int(max_attempts)
        except Exception:
            resolved_max_attempts = 6
        job = Job(
            name=name,
            target_count=target_count,
            session_type=session_type,
            max_attempts=max(1, min(resolved_max_attempts, 15)),
        )
        self.jobs[job.id] = job
        self._save_jobs()
        if make_current:
            self.set_current_job(job.id)
        self.logger.info("Created job %s", job.id)
        return job

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def list_jobs(self) -> list[Job]:
        return list(self.jobs.values())

    def update_job(self, job_id: str, **fields) -> Job | None:
        job = self.jobs.get(job_id)
        if not job:
            return None
        for key, val in fields.items():
            if hasattr(job, key):
                setattr(job, key, val)
        job.updated_at = datetime.now(timezone.utc).isoformat()
        self._save_jobs()
        self.logger.info("Updated job %s with %s", job_id, fields)
        return job

    def delete_job(self, job_id: str) -> bool:
        job_id = str(job_id or "").strip()
        if not job_id or job_id not in self.jobs:
            return False
        del self.jobs[job_id]
        if self.current_job_id == job_id:
            self.current_job_id = None
            self._clear_current_pointer()
        self._save_jobs()
        self.logger.info("Deleted job %s", job_id)
        return True

    # Current job pointer ------------------------------------------------
    def set_current_job(self, job_id: str) -> bool:
        if job_id not in self.jobs:
            return False
        self.current_job_id = job_id
        self._write_current_pointer(job_id)
        self.logger.info("Set current job: %s", job_id)
        return True

    def get_current_job(self) -> Job | None:
        if self.current_job_id and self.current_job_id in self.jobs:
            return self.jobs[self.current_job_id]
        # fallback to disk pointer if memory lost
        pointer = _read_json(CURRENT_JOB_PATH) or {}
        job_id = pointer.get("job_id")
        if job_id and job_id in self.jobs:
            self.current_job_id = job_id
            return self.jobs[job_id]
        return None

    # Persistence --------------------------------------------------------
    def _load_from_disk(self) -> None:
        data = _read_json(JOBS_PATH) or {}
        jobs_block = data.get("jobs") if isinstance(data, dict) else data
        loaded: dict[str, Job] = {}
        if isinstance(jobs_block, dict):
            for job_id, payload in jobs_block.items():
                job_obj = _deserialize_job(payload)
                if job_obj:
                    loaded[job_obj.id] = job_obj
        elif isinstance(jobs_block, list):
            for payload in jobs_block:
                job_obj = _deserialize_job(payload)
                if job_obj:
                    loaded[job_obj.id] = job_obj
        self.jobs = loaded

        pointer = _read_json(CURRENT_JOB_PATH) or {}
        job_id = pointer.get("job_id")
        if job_id and job_id in self.jobs:
            self.current_job_id = job_id

    def _save_jobs(self) -> None:
        JOBS_PATH.parent.mkdir(parents=True, exist_ok=True)
        data = {"jobs": {job_id: _job_to_dict(job) for job_id, job in self.jobs.items()}}
        JOBS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def _write_current_pointer(self, job_id: str) -> None:
        CURRENT_JOB_PATH.parent.mkdir(parents=True, exist_ok=True)
        CURRENT_JOB_PATH.write_text(json.dumps({"job_id": job_id}, ensure_ascii=False, indent=2), encoding="utf-8")

    def _clear_current_pointer(self) -> None:
        try:
            CURRENT_JOB_PATH.unlink(missing_ok=True)
        except TypeError:
            if CURRENT_JOB_PATH.exists():
                CURRENT_JOB_PATH.unlink()
        except Exception:
            pass


# Helpers accessible to other modules ----------------------------------------
def load_current_job_record() -> Optional[Dict[str, Any]]:
    """Best-effort load of the current job record from disk."""
    jobs_data = _read_json(JOBS_PATH) or {}
    jobs_block = jobs_data.get("jobs", {})
    pointer = _read_json(CURRENT_JOB_PATH) or {}
    job_id = pointer.get("job_id")
    if not job_id:
        return None
    record = jobs_block.get(job_id)
    return record


def _read_json(path: Path) -> Dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8") or "{}")
    except Exception:
        return None


def _deserialize_job(payload: Dict[str, Any] | None) -> Optional[Job]:
    if not isinstance(payload, dict):
        return None
    fields = {k: v for k, v in payload.items() if k in Job.__dataclass_fields__}
    try:
        return Job(**fields)
    except Exception:
        return None


def _job_to_dict(job: Job) -> Dict[str, Any]:
    return {
        "id": job.id,
        "name": job.name,
        "target_count": job.target_count,
        "session_type": job.session_type,
        "max_attempts": int(getattr(job, "max_attempts", 6) or 6),
        "completed_count": job.completed_count,
        "partial_count": job.partial_count,
        "failed_count": job.failed_count,
        "status": job.status,
        "stop_reason": job.stop_reason,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
    }
