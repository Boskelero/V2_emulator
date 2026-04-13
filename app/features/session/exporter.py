from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from app.features.fivesim.storage import load_current_account_record

EXPORT_ROOT = Path("sessions")


def export_pyrogram_session_bundle(
    *,
    phone_key: str,
    session_string: str,
    account_snapshot: dict | None = None,
    logger=None,
) -> tuple[bool, Optional[Path], bool, Optional[str]]:
    return _export_session_bundle(
        phone_key=phone_key,
        session_string=session_string,
        account_snapshot=account_snapshot,
        session_dir_name="pyrogram",
        session_label="Pyrogram",
        logger=logger,
    )


def export_telethon_session_bundle(
    *,
    phone_key: str,
    session_string: str,
    account_snapshot: dict | None = None,
    logger=None,
) -> tuple[bool, Optional[Path], bool, Optional[str]]:
    return _export_session_bundle(
        phone_key=phone_key,
        session_string=session_string,
        account_snapshot=account_snapshot,
        session_dir_name="telethon",
        session_label="Telethon",
        logger=logger,
    )


def _export_session_bundle(
    *,
    phone_key: str,
    session_string: str,
    account_snapshot: dict | None,
    session_dir_name: str,
    session_label: str,
    logger=None,
) -> tuple[bool, Optional[Path], bool, Optional[str]]:
    try:
        account = account_snapshot if isinstance(account_snapshot, dict) else (load_current_account_record() or {})
        export_dir = EXPORT_ROOT / str(phone_key)
        export_dir.mkdir(parents=True, exist_ok=True)
        session_dir = export_dir / session_dir_name
        session_dir.mkdir(parents=True, exist_ok=True)
        if logger:
            logger.info("session_export_dir_created path=%s", export_dir)
            logger.info("session_export_dir_created path=%s", session_dir)

        (session_dir / "session.txt").write_text(str(session_string), encoding="utf-8")
        if logger:
            logger.info("session_export_file_written file=%s/session.txt", session_dir_name)

        (export_dir / "account.json").write_text(
            json.dumps(account, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if logger:
            logger.info("session_export_file_written file=account.json")

        f2a_value = _extract_f2a_value(account)
        f2a_written = False
        if f2a_value:
            (export_dir / "f2a.txt").write_text(str(f2a_value), encoding="utf-8")
            f2a_written = True
            if logger:
                logger.info("session_export_file_written file=f2a.txt")

        _write_or_update_meta(
            export_dir=export_dir,
            phone_key=str(phone_key),
            account=account,
            has_f2a=f2a_written,
            fallback_session_label=session_label,
            logger=logger,
        )
        if logger:
            logger.info("session_export_file_written file=meta.txt")

        return True, export_dir, f2a_written, None
    except Exception as exc:
        if logger:
            logger.warning("session_export_failed error=%s", exc)
        try:
            fallback_dir = EXPORT_ROOT / str(phone_key)
        except Exception:
            fallback_dir = None
        return False, fallback_dir, False, str(exc)


def _write_or_update_meta(
    *,
    export_dir: Path,
    phone_key: str,
    account: dict,
    has_f2a: bool,
    fallback_session_label: str,
    logger=None,
) -> None:
    meta_path = export_dir / "meta.txt"
    lines: list[str]
    if meta_path.exists():
        try:
            lines = meta_path.read_text(encoding="utf-8").splitlines()
        except Exception:
            lines = []
    else:
        lines = []

    existing_created_at = _read_meta_value(lines, "Created At")
    created_at = existing_created_at or _resolve_created_at(account)
    session_types = _resolve_session_types(account, fallback_session_label=fallback_session_label)

    _upsert_meta_line(lines, "Phone", phone_key)
    _upsert_meta_line(lines, "Session Types", session_types)
    _upsert_meta_line(lines, "Created At", created_at)
    _upsert_meta_line(lines, "Has F2A", "yes" if has_f2a else "no")

    meta_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if logger:
        logger.info("session_export_meta_written path=%s", meta_path)


def _read_meta_value(lines: list[str], key: str) -> Optional[str]:
    prefix = f"{key}:"
    for line in lines:
        if line.startswith(prefix):
            return line[len(prefix) :].strip()
    return None


def _upsert_meta_line(lines: list[str], key: str, value: str) -> None:
    prefix = f"{key}:"
    for idx, line in enumerate(lines):
        if line.startswith(prefix):
            lines[idx] = f"{key}: {value}"
            return
    lines.append(f"{key}: {value}")


def _resolve_session_types(account: dict, *, fallback_session_label: str) -> str:
    labels: list[str] = []
    pyrogram = account.get("pyrogram") if isinstance(account, dict) else None
    if isinstance(pyrogram, dict) and pyrogram.get("session_string"):
        labels.append("Pyrogram")
    telethon = account.get("telethon") if isinstance(account, dict) else None
    if isinstance(telethon, dict) and telethon.get("session_string"):
        labels.append("Telethon")

    if not labels:
        labels.append(fallback_session_label)
    return ", ".join(labels)


def _extract_f2a_value(account: dict) -> Optional[str]:
    telegram = account.get("telegram") or {}
    candidates = [
        telegram.get("two_step_password") if isinstance(telegram, dict) else None,
        account.get("telegram_two_step_password"),
        account.get("two_step_password"),
    ]
    for value in candidates:
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return None


def _resolve_created_at(account: dict) -> str:
    if isinstance(account, dict):
        pyrogram = account.get("pyrogram")
        if isinstance(pyrogram, dict):
            saved_at = pyrogram.get("session_saved_at")
            if saved_at:
                return str(saved_at)
        telethon = account.get("telethon")
        if isinstance(telethon, dict):
            saved_at = telethon.get("session_saved_at")
            if saved_at:
                return str(saved_at)
    return datetime.now(timezone.utc).isoformat()
