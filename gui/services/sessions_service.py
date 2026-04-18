from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from gui.services.common import file_mtime, fmt_dt, parse_iso, project_path, read_json


class SessionsDataService:
    def __init__(self):
        self.sessions_root = project_path("sessions")

    def load_sessions(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        if not self.sessions_root.exists():
            return rows

        for export_dir in sorted(self.sessions_root.iterdir()):
            if not export_dir.is_dir():
                continue

            phone_key = export_dir.name
            pyrogram_file = export_dir / "pyrogram" / "session.txt"
            telethon_file = export_dir / "telethon" / "session.txt"
            tdata_dir = export_dir / "tdata"
            account_json = export_dir / "account.json"
            meta_file = export_dir / "meta.txt"

            pyrogram_exists = pyrogram_file.exists()
            telethon_exists = telethon_file.exists()
            tdata_exists = tdata_dir.exists()

            if pyrogram_exists and telethon_exists:
                session_mode = "both"
            elif pyrogram_exists:
                session_mode = "pyrogram"
            elif telethon_exists:
                session_mode = "telethon"
            elif tdata_exists:
                session_mode = "tdata"
            else:
                session_mode = "-"

            account_state = "-"
            created_raw = None
            phone_number = ""
            if account_json.exists():
                payload = read_json(account_json)
                if isinstance(payload, dict):
                    account_state = str(payload.get("state") or payload.get("status") or "-")
                    phone_number = str(payload.get("phone_number") or "")
                    timestamps = payload.get("timestamps") if isinstance(payload.get("timestamps"), dict) else {}
                    created_raw = timestamps.get("created_at") or payload.get("created_at")

            if not created_raw and meta_file.exists():
                created_raw = self._extract_meta_value(meta_file, "Created At")

            created_sort = parse_iso(created_raw) or file_mtime(export_dir)

            rows.append(
                {
                    "phone_key": phone_key,
                    "phone_number": phone_number,
                    "session_mode": session_mode,
                    "pyrogram": "ready" if pyrogram_exists else "-",
                    "telethon": "ready" if telethon_exists else "-",
                    "tdata": "ready" if tdata_exists else "-",
                    "account_state": account_state,
                    "export_path": str(export_dir.resolve()),
                    "created_at": fmt_dt(created_raw) if created_raw else fmt_dt(file_mtime(export_dir)),
                    "created_sort": created_sort or datetime.min,
                }
            )

        rows.sort(key=lambda item: item.get("created_sort") or datetime.min, reverse=True)
        return rows

    def count_exports(self) -> int:
        return len(self.load_sessions())

    def _extract_meta_value(self, meta_file: Path, key: str) -> str | None:
        prefix = f"{key}:"
        try:
            for line in meta_file.read_text(encoding="utf-8").splitlines():
                if line.startswith(prefix):
                    return line[len(prefix) :].strip()
        except Exception:
            return None
        return None

