from __future__ import annotations

from datetime import datetime, timezone
from typing import Tuple, Optional

from app.features.fivesim.storage import load_current_account_record, update_account_record
from app.features.telegram.config import load_telegram_config
from app.features.telegram.flow.mytelegram_code import (
    _ensure_telegram_foreground,
    _open_chat_by_coords,
    _tap_and_extract_code,
)


def build_pyrogram_session(
    *,
    return_string: bool = False,
    logger=None,
    adb=None,
    serial: Optional[str] = None,
    backend=None,
) -> Tuple[bool, Optional[str], Optional[str]] | bool:
    """
    Build a pyrogram session string using current account's api_id/api_hash.

    Non-blocking: if we cannot build unattended (no existing session string and no automated code path),
    return a truthful failure reason without prompting.

    Returns:
        (success, session_string, reason) when return_string=True
        success (bool) when return_string=False
    """
    try:
        from pyrogram import Client
    except Exception as exc:  # pragma: no cover - optional dep
        msg = f"pyrogram_missing:{exc}"
        if logger:
            logger.error(msg)
        return (False, None, msg) if return_string else False

    account = load_current_account_record() or {}
    phone_key = account.get("phone_key")
    phone_number = account.get("phone_number")
    mt = account.get("my_telegram") or {}
    api_id = mt.get("api_id")
    api_hash = mt.get("api_hash")

    existing_session = (account.get("pyrogram") or {}).get("session_string")
    if existing_session:
        if return_string:
            return True, existing_session, None
        return True

    if not phone_key or not phone_number:
        msg = "missing_phone"
        return (False, None, msg) if return_string else False
    if not api_id or not api_hash:
        msg = "missing_api_credentials"
        return (False, None, msg) if return_string else False

    if adb is None or serial is None:
        msg = "session_adb_missing"
        return (False, None, msg) if return_string else False

    # Attempt unattended code retrieval from Telegram app (code is delivered to Telegram client).
    code = _fetch_code_from_telegram_app(adb=adb, serial=serial, backend=backend, logger=logger)
    if not code:
        msg = "session_code_not_found"
        return (False, None, msg) if return_string else False

    try:
        with Client(
            name=":memory:",
            api_id=int(api_id),
            api_hash=str(api_hash),
            phone_number=str(phone_number),
            in_memory=True,
        ) as app:
            app.send_code(phone_number)
            app.sign_in(phone_number, code)
            session_string = app.export_session_string()
    except Exception as exc:
        msg = f"session_build_failed:{exc}"
        if logger:
            logger.warning(msg)
        return (False, None, msg) if return_string else False

    now = datetime.now(timezone.utc).isoformat()
    update_account_record(
        phone_key,
        {
            "pyrogram": {"session_string": session_string, "session_saved_at": now},
            "state": "COMPLETE",
            "final_status": "COMPLETE",
            "preserve": True,  # keep COMPLETE preserved for QA inspection
        },
    )
    if logger:
        logger.info("Pyrogram session built and saved for %s", phone_key)
    if return_string:
        return True, session_string, None
    return True


def _fetch_code_from_telegram_app(*, adb, serial: str, backend=None, logger=None) -> Optional[str]:
    cfg_pkg = load_telegram_config().package
    ok_fg = _ensure_telegram_foreground(adb=adb, serial=serial, logger=logger, backend=backend, instance_name=None, package=cfg_pkg)
    if not ok_fg:
        if logger:
            logger.info("Could not foreground Telegram to fetch code.")
        return None
    if not _open_chat_by_coords(adb=adb, serial=serial, logger=logger):
        return None
    code_ok, code = _tap_and_extract_code(adb=adb, serial=serial, logger=logger)
    if code_ok and code:
        return code
    return None
