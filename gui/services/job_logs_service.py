from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from gui.services.common import project_path


@dataclass(frozen=True)
class JobLogSnapshot:
    source: str
    path: str
    lines: list[str]


class JobLogsService:
    def __init__(self):
        self.jobs_logs_dir = project_path("logs/jobs")
        self.app_log = project_path("logs/app.log")

    def read_for_job(self, job_id: str, *, limit: int = 400) -> JobLogSnapshot:
        resolved_id = str(job_id or "").strip()
        if not resolved_id:
            return self._read_app_recent(limit=limit)

        job_log = self.jobs_logs_dir / f"{resolved_id}.log"
        if job_log.exists():
            lines = job_log.read_text(encoding="utf-8", errors="replace").splitlines()
            return JobLogSnapshot(
                source="job",
                path=str(job_log),
                lines=lines[-limit:],
            )

        if not self.app_log.exists():
            return JobLogSnapshot(source="none", path="-", lines=[])

        all_lines = self.app_log.read_text(encoding="utf-8", errors="replace").splitlines()
        filtered = [line for line in all_lines if resolved_id in line]
        if filtered:
            return JobLogSnapshot(
                source="app-filtered",
                path=str(self.app_log),
                lines=filtered[-limit:],
            )
        return JobLogSnapshot(
            source="app-recent",
            path=str(self.app_log),
            lines=all_lines[-limit:],
        )

    def _read_app_recent(self, *, limit: int) -> JobLogSnapshot:
        if not self.app_log.exists():
            return JobLogSnapshot(source="none", path="-", lines=[])
        lines = self.app_log.read_text(encoding="utf-8", errors="replace").splitlines()
        return JobLogSnapshot(
            source="app-recent",
            path=str(self.app_log),
            lines=lines[-limit:],
        )

