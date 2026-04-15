from __future__ import annotations

import inspect
from datetime import datetime, timezone
from typing import Tuple, Optional

from app.features.fivesim.storage import load_current_account_record, update_account_record
from app.features.session.event_loop import ensure_main_event_loop
from app.features.session.exporter import export_pyrogram_session_bundle
from app.features.session.telegram_code_flow import (
    fetch_telegram_login_code,
)

PYROGRAM_BACK_TO_DASHBOARD_TAP_XY = (70, 155)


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
    ensure_main_event_loop()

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
    export_phone_key = str(phone_key or str(phone_number or "").lstrip("+") or "")

    existing_session = (account.get("pyrogram") or {}).get("session_string")
    if existing_session:
        if logger:
            logger.info("Pyrogram session already exists for %s; skipping rebuild.", phone_key or "unknown")
        if export_phone_key:
            export_ok, export_dir, _, export_reason = export_pyrogram_session_bundle(
                phone_key=export_phone_key,
                session_string=str(existing_session),
                account_snapshot=account,
                logger=logger,
            )
            if not export_ok and logger:
                logger.warning(
                    "Pyrogram session export incomplete phone_key=%s dir=%s reason=%s",
                    export_phone_key,
                    export_dir,
                    export_reason or "unknown",
                )
            if return_string:
                return True, existing_session, (None if export_ok else "export_failed")
            return True
        if return_string:
            return True, existing_session, None
        return True

    if not phone_key or not phone_number:
        msg = "missing_phone"
        if logger:
            logger.warning("Pyrogram session build failed: %s", msg)
        return (False, None, msg) if return_string else False
    if not api_id or not api_hash:
        msg = "missing_api_credentials"
        if logger:
            logger.warning("Pyrogram session build failed: %s", msg)
        return (False, None, msg) if return_string else False

    if adb is None or serial is None:
        msg = "session_adb_missing"
        if logger:
            logger.warning("Pyrogram session build failed: %s", msg)
        return (False, None, msg) if return_string else False

    app = Client(
        name=":memory:",
        api_id=int(api_id),
        api_hash=str(api_hash),
        phone_number=str(phone_number),
        in_memory=True,
    )

    try:
        already_authorized = app.connect()
        if already_authorized:
            if logger:
                logger.info("Pyrogram client already authorized; exporting session for %s", phone_key)
            session_string = app.export_session_string()
        else:
            sent = app.send_code(str(phone_number))
            phone_code_hash = getattr(sent, "phone_code_hash", None)

            code, code_reason = fetch_telegram_login_code(
                adb=adb,
                serial=serial,
                backend=backend,
                prefer_fixed_path=True,
                logger=logger,
            )
            if not code:
                msg = code_reason or "session_code_not_found"
                if logger:
                    logger.warning("Pyrogram session build failed: %s", msg)
                return (False, None, msg) if return_string else False

            sign_in_params = inspect.signature(app.sign_in).parameters
            if "phone_code_hash" in sign_in_params:
                if not phone_code_hash:
                    msg = "session_phone_code_hash_missing"
                    if logger:
                        logger.warning("Pyrogram session build failed: %s", msg)
                    return (False, None, msg) if return_string else False
                app.sign_in(
                    phone_number=str(phone_number),
                    phone_code_hash=str(phone_code_hash),
                    phone_code=str(code),
                )
            else:
                app.sign_in(
                    phone_number=str(phone_number),
                    phone_code=str(code),
                )
            session_string = app.export_session_string()
    except Exception as exc:
        msg = f"session_build_failed:{exc}"
        if logger:
            logger.warning(msg)
        return (False, None, msg) if return_string else False
    finally:
        try:
            app.disconnect()
        except Exception:
            pass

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

    account_snapshot = load_current_account_record() or account
    export_ok, export_dir, _, export_reason = export_pyrogram_session_bundle(
        phone_key=export_phone_key,
        session_string=str(session_string),
        account_snapshot=account_snapshot,
        logger=logger,
    )
    if not export_ok and logger:
        logger.warning(
            "Pyrogram session export incomplete phone_key=%s dir=%s reason=%s",
            phone_key,
            export_dir,
            export_reason or "unknown",
        )
    if export_ok:
        _tap_back_to_dashboard_after_pyrogram_success(
            adb=adb,
            serial=serial,
            logger=logger,
        )

    if return_string:
        return True, session_string, (None if export_ok else "export_failed")
    return True


def _tap_back_to_dashboard_after_pyrogram_success(*, adb, serial: Optional[str], logger=None) -> None:
    if adb is None or not serial:
        return
    x, y = PYROGRAM_BACK_TO_DASHBOARD_TAP_XY
    try:
        adb.shell(f"input tap {x} {y}", device=serial)
    except Exception as exc:
        if logger:
            logger.warning("pyrogram_session_back_to_dashboard_tap_failed error=%s", exc)
        return
    if logger:
        logger.info("pyrogram_session_back_to_dashboard_tap x=%s y=%s", x, y)
