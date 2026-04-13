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
    """
    Export human-friendly session bundle under sessions/<phone_key>/.
    Returns: (ok, export_dir, f2a_written, reason)
    """
    try:
        account = account_snapshot if isinstance(account_snapshot, dict) else (load_current_account_record() or {})
        export_dir = EXPORT_ROOT / str(phone_key)
        export_dir.mkdir(parents=True, exist_ok=True)
        pyrogram_dir = export_dir / "pyrogram"
        pyrogram_dir.mkdir(parents=True, exist_ok=True)
        if logger:
            logger.info("session_export_dir_created path=%s", export_dir)
            logger.info("session_export_dir_created path=%s", pyrogram_dir)

        (pyrogram_dir / "session.txt").write_text(str(session_string), encoding="utf-8")
        if logger:
            logger.info("session_export_file_written file=pyrogram/session.txt")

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

        created_at = _resolve_created_at(account)
        meta_content = (
            f"Phone: {phone_key}\n"
            f"Session Types: Pyrogram\n"
            f"Created At: {created_at}\n"
            f"Has F2A: {'yes' if f2a_written else 'no'}\n"
        )
        (export_dir / "meta.txt").write_text(meta_content, encoding="utf-8")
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
    pyrogram = account.get("pyrogram") if isinstance(account, dict) else None
    if isinstance(pyrogram, dict):
        saved_at = pyrogram.get("session_saved_at")
        if saved_at:
            return str(saved_at)
    return datetime.now(timezone.utc).isoformat()
