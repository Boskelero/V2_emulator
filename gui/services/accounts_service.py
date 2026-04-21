from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from gui.services.common import fmt_dt, parse_iso, project_path, read_json


class AccountsDataService:
    BUCKETS = ("active", "success", "failed")

    def __init__(self):
        self.base_dir = project_path("data/accounts")
        self.bucket_dirs: dict[str, Path] = {bucket: self.base_dir / bucket for bucket in self.BUCKETS}

    def load_accounts_by_bucket(self) -> dict[str, list[dict[str, Any]]]:
        grouped: dict[str, list[dict[str, Any]]] = {bucket: [] for bucket in self.BUCKETS}
        for bucket, directory in self.bucket_dirs.items():
            if not directory.exists():
                continue
            for path in sorted(directory.glob("*.json")):
                payload = read_json(path)
                if not isinstance(payload, dict):
                    continue
                grouped[bucket].append(self._to_row(payload, bucket=bucket, source_path=path))
            grouped[bucket].sort(key=lambda item: item.get("updated_sort") or datetime.min, reverse=True)
        return grouped

    def load_all_accounts(self) -> list[dict[str, Any]]:
        grouped = self.load_accounts_by_bucket()
        rows: list[dict[str, Any]] = []
        for bucket in self.BUCKETS:
            rows.extend(grouped.get(bucket, []))
        rows.sort(key=lambda item: item.get("updated_sort") or datetime.min, reverse=True)
        return rows

    def counts(self) -> dict[str, int]:
        grouped = self.load_accounts_by_bucket()
        return {
            "active": len(grouped.get("active", [])),
            "success": len(grouped.get("success", [])),
            "failed": len(grouped.get("failed", [])),
        }

    def _to_row(self, payload: dict[str, Any], *, bucket: str, source_path: Path) -> dict[str, Any]:
        phone_key = str(payload.get("phone_key") or "").strip()
        if not phone_key:
            phone_key = str(payload.get("phone_number") or "").lstrip("+") or source_path.stem

        mt_block = payload.get("my_telegram") if isinstance(payload.get("my_telegram"), dict) else {}
        telegram_block = payload.get("telegram") if isinstance(payload.get("telegram"), dict) else {}
        timestamps = payload.get("timestamps") if isinstance(payload.get("timestamps"), dict) else {}

        created_raw = timestamps.get("created_at") or payload.get("created_at")
        updated_raw = (
            payload.get("last_updated_at")
            or timestamps.get("updated_at")
            or payload.get("updated_at")
            or created_raw
        )
        updated_sort = parse_iso(updated_raw) or parse_iso(created_raw)

        api_configured = bool(mt_block.get("api_id") and mt_block.get("api_hash"))
        mytg_status = "configured" if api_configured else "pending"
        tg_status = "logged_in" if bool(telegram_block.get("logged_in")) else "not_logged_in"
        workflow_state = self._resolve_workflow_state(payload)
        partial_reason = str(payload.get("partial_reason") or "").strip() or "-"
        state_value = str(payload.get("state") or payload.get("status") or "-")

        return {
            "bucket": bucket,
            "phone_key": phone_key,
            "phone_number": str(payload.get("phone_number") or ""),
            "country": str(payload.get("country") or "-"),
            "operator": str(payload.get("operator") or "-"),
            "status": str(payload.get("status") or "-"),
            "state": state_value,
            "workflow_state": workflow_state,
            "partial_reason": partial_reason,
            "session_type": str(payload.get("session_type") or "both"),
            "runtime_name": str(payload.get("runtime_name") or "-"),
            "telegram_status": tg_status,
            "mytelegram_status": mytg_status,
            "api_configured": "yes" if api_configured else "no",
            "created_at": fmt_dt(created_raw),
            "updated_at": fmt_dt(updated_raw),
            "source_path": str(source_path),
            "updated_sort": updated_sort,
        }

    def _resolve_workflow_state(self, payload: dict[str, Any]) -> str:
        token = str(payload.get("workflow_state") or "").strip().upper()
        if token:
            return token
        legacy_state = str(payload.get("state") or payload.get("status") or "").strip().upper()
        if legacy_state in {"MYTG_PENDING", "MYTG_API_FORM_PENDING"}:
            return "STAGE1_READY"
        if legacy_state == "SESSION_PENDING":
            return "STAGE3_PENDING"
        if legacy_state == "COMPLETE":
            return "COMPLETE"
        if legacy_state in {"FAILED", "FAILED_HARD"}:
            return "FAILED_HARD"
        if legacy_state:
            return "NEW"
        return "-"

