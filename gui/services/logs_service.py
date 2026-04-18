from __future__ import annotations

import re
from typing import Any

from gui.services.common import project_path


LOG_LINE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) \[([A-Z]+)\] ([^:]+): (.*)$")


class LogsDataService:
    def __init__(self):
        self.log_path = project_path("logs/app.log")

    def load_recent(self, *, limit: int = 200) -> list[dict[str, Any]]:
        if not self.log_path.exists():
            return []

        lines = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        if not lines:
            return []

        recent = list(reversed(lines[-limit:]))
        rows: list[dict[str, Any]] = []
        for raw in recent:
            parsed = self._parse_line(raw)
            rows.append(parsed)
        return rows

    def latest_activity(self) -> str:
        rows = self.load_recent(limit=1)
        if not rows:
            return "-"
        return str(rows[0].get("timestamp") or "-")

    def _parse_line(self, raw: str) -> dict[str, Any]:
        match = LOG_LINE_RE.match(raw.strip())
        if not match:
            return {
                "timestamp": "-",
                "level": "-",
                "source": "log",
                "message": raw.strip(),
                "raw_line": raw,
            }
        timestamp, level, source, message = match.groups()
        return {
            "timestamp": timestamp,
            "level": level,
            "source": source,
            "message": message,
            "raw_line": raw,
        }

