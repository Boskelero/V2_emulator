from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from gui.services.common import file_mtime, fmt_dt, parse_iso, project_path, read_json


class RuntimesDataService:
    def __init__(self):
        self.browser_state_dir = project_path("data/runtime/browser_state")
        self.accounts_dir = project_path("data/accounts")
        self.sessions_root = project_path("sessions")
        self.template_name = os.getenv("LDPLAYER_TEMPLATE", "LDPlayer_template")

    def load_runtimes(self) -> list[dict[str, Any]]:
        records: dict[str, dict[str, Any]] = {}

        self._load_browser_state_records(records)
        self._load_account_runtime_records(records)

        rows: list[dict[str, Any]] = []
        for rec in records.values():
            role = "template" if rec["runtime_name"].lower() == self.template_name.lower() else "runtime"
            browser_state = "present" if rec.get("source_path") else "missing"

            active_links = int(rec.get("active_links") or 0)
            total_links = int(rec.get("total_links") or 0)
            session_exports = int(rec.get("session_exports") or 0)

            if active_links > 0:
                status_note = "linked_active_account"
            elif total_links > 0:
                status_note = "historical_runtime"
            elif rec.get("verified_ip"):
                status_note = "proxy_verified_runtime"
            else:
                status_note = "detected_from_state_only"

            rows.append(
                {
                    "name": rec["runtime_name"],
                    "role": role,
                    "state": status_note,
                    "verified_ip": rec.get("verified_ip") or "-",
                    "host_ip": rec.get("host_ip") or "-",
                    "browser_state": browser_state,
                    "session_presence": f"{session_exports} export(s)",
                    "last_seen": fmt_dt(rec.get("last_seen")),
                    "source_path": rec.get("source_path") or "-",
                    "sort_value": rec.get("last_seen") or datetime.min,
                }
            )

        rows.sort(key=lambda item: item.get("sort_value") or datetime.min, reverse=True)
        return rows

    def _load_browser_state_records(self, records: dict[str, dict[str, Any]]) -> None:
        if not self.browser_state_dir.exists():
            return

        for state_file in self.browser_state_dir.glob("*.json"):
            payload = read_json(state_file)
            if not isinstance(payload, dict):
                continue

            runtime_name = str(payload.get("emulator_name") or state_file.stem)
            key = self._safe_runtime_key(runtime_name)
            rec = records.setdefault(
                key,
                {
                    "runtime_name": runtime_name,
                    "verified_ip": None,
                    "host_ip": None,
                    "last_seen": None,
                    "source_path": None,
                    "total_links": 0,
                    "active_links": 0,
                    "session_exports": 0,
                },
            )
            rec["runtime_name"] = runtime_name
            rec["source_path"] = str(state_file.resolve())

            browser_block = payload.get("browser") if isinstance(payload.get("browser"), dict) else {}
            proxy_block = browser_block.get("proxy_verification") if isinstance(browser_block.get("proxy_verification"), dict) else {}
            rec["verified_ip"] = proxy_block.get("verified_ip") or rec.get("verified_ip")
            rec["host_ip"] = proxy_block.get("host_ip") or rec.get("host_ip")

            seen = parse_iso(proxy_block.get("verified_at")) or file_mtime(state_file)
            if seen and (rec.get("last_seen") is None or seen > rec["last_seen"]):
                rec["last_seen"] = seen

    def _load_account_runtime_records(self, records: dict[str, dict[str, Any]]) -> None:
        buckets = ("active", "success", "failed")
        for bucket in buckets:
            directory = self.accounts_dir / bucket
            if not directory.exists():
                continue
            for account_path in directory.glob("*.json"):
                payload = read_json(account_path)
                if not isinstance(payload, dict):
                    continue
                runtime_name = str(payload.get("runtime_name") or "").strip()
                if not runtime_name:
                    continue

                key = self._safe_runtime_key(runtime_name)
                rec = records.setdefault(
                    key,
                    {
                        "runtime_name": runtime_name,
                        "verified_ip": None,
                        "host_ip": None,
                        "last_seen": None,
                        "source_path": None,
                        "total_links": 0,
                        "active_links": 0,
                        "session_exports": 0,
                    },
                )
                rec["runtime_name"] = runtime_name
                rec["total_links"] = int(rec.get("total_links") or 0) + 1
                if bucket == "active":
                    rec["active_links"] = int(rec.get("active_links") or 0) + 1

                phone_key = str(payload.get("phone_key") or "").strip()
                if phone_key and (self.sessions_root / phone_key).exists():
                    rec["session_exports"] = int(rec.get("session_exports") or 0) + 1

                last_updated = parse_iso(payload.get("last_updated_at"))
                if last_updated and (rec.get("last_seen") is None or last_updated > rec["last_seen"]):
                    rec["last_seen"] = last_updated

    def _safe_runtime_key(self, name: str) -> str:
        raw = str(name or "runtime").strip().lower()
        safe = re.sub(r"[^a-z0-9._-]+", "_", raw).strip("._-")
        return safe or "runtime"

