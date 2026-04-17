from __future__ import annotations

import asyncio
import inspect
from datetime import datetime, timezone
from typing import Optional, Tuple

from app.features.fivesim.storage import load_current_account_record, update_account_record
from app.features.session.event_loop import ensure_main_event_loop
from app.features.session.exporter import export_telethon_session_bundle
from app.features.session.telegram_code_flow import fetch_telegram_login_code_for_telethon

TELETHON_BACK_TO_DASHBOARD_TAP_XY = (70, 155)


def build_telethon_session(
    *,
    return_string: bool = False,
    logger=None,
    adb=None,
    serial: Optional[str] = None,
    backend=None,
) -> Tuple[bool, Optional[str], Optional[str]] | bool:
    ensure_main_event_loop()

    try:
        from telethon import TelegramClient
        from telethon.errors import SessionPasswordNeededError
        from telethon.sessions import StringSession
    except Exception as exc:  # pragma: no cover - optional dep
        msg = f"telethon_missing:{exc}"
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

    existing_session = (account.get("telethon") or {}).get("session_string")
    if existing_session:
        if logger:
            logger.info("Telethon session already exists for %s; skipping rebuild.", phone_key or "unknown")
        if export_phone_key:
            export_ok, export_dir, _, export_reason = export_telethon_session_bundle(
                phone_key=export_phone_key,
                session_string=str(existing_session),
                account_snapshot=account,
                logger=logger,
            )
            if not export_ok and logger:
                logger.warning(
                    "Telethon session export incomplete phone_key=%s dir=%s reason=%s",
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
            logger.warning("Telethon session build failed: %s", msg)
        return (False, None, msg) if return_string else False
    if not api_id or not api_hash:
        msg = "missing_api_credentials"
        if logger:
            logger.warning("Telethon session build failed: %s", msg)
        return (False, None, msg) if return_string else False
    if adb is None or serial is None:
        msg = "session_adb_missing"
        if logger:
            logger.warning("Telethon session build failed: %s", msg)
        return (False, None, msg) if return_string else False

    try:
        ok, session_string, build_reason = asyncio.run(
            _build_telethon_session_async(
                TelegramClient=TelegramClient,
                StringSession=StringSession,
                SessionPasswordNeededError=SessionPasswordNeededError,
                phone_key=str(phone_key),
                phone_number=str(phone_number),
                api_id=int(api_id),
                api_hash=str(api_hash),
                adb=adb,
                serial=serial,
                backend=backend,
                logger=logger,
            )
        )
    finally:
        ensure_main_event_loop()

    if not ok or not session_string:
        return (False, None, build_reason or "session_string_empty") if return_string else False

    now = datetime.now(timezone.utc).isoformat()
    update_account_record(
        str(phone_key),
        {
            "telethon": {
                "session_string": str(session_string),
                "session_saved_at": now,
            }
        },
    )
    if logger:
        logger.info("Telethon session built and saved for %s", phone_key)

    account_snapshot = load_current_account_record() or account
    export_ok, export_dir, _, export_reason = export_telethon_session_bundle(
        phone_key=export_phone_key,
        session_string=str(session_string),
        account_snapshot=account_snapshot,
        logger=logger,
    )
    if not export_ok and logger:
        logger.warning(
            "Telethon session export incomplete phone_key=%s dir=%s reason=%s",
            phone_key,
            export_dir,
            export_reason or "unknown",
        )
    if export_ok:
        _tap_back_to_dashboard_after_telethon_success(
            adb=adb,
            serial=serial,
            logger=logger,
        )

    if return_string:
        return True, str(session_string), (None if export_ok else "export_failed")
    return True


def _tap_back_to_dashboard_after_telethon_success(*, adb, serial: Optional[str], logger=None) -> None:
    if adb is None or not serial:
        return
    x, y = TELETHON_BACK_TO_DASHBOARD_TAP_XY
    try:
        adb.shell(f"input tap {x} {y}", device=serial)
    except Exception as exc:
        if logger:
            logger.warning("telethon_session_back_to_dashboard_tap_failed error=%s", exc)
        return
    if logger:
        logger.info("telethon_session_back_to_dashboard_tap x=%s y=%s", x, y)


async def _build_telethon_session_async(
    *,
    TelegramClient,
    StringSession,
    SessionPasswordNeededError,
    phone_key: str,
    phone_number: str,
    api_id: int,
    api_hash: str,
    adb=None,
    serial: Optional[str] = None,
    backend=None,
    logger=None,
) -> Tuple[bool, Optional[str], Optional[str]]:
    client = TelegramClient(StringSession(), int(api_id), str(api_hash))
    session_string: Optional[str] = None
    try:
        await client.connect()
        if await client.is_user_authorized():
            if logger:
                logger.info("Telethon client already authorized; exporting session for %s", phone_key)
            session_string = client.session.save()
            return True, session_string, None

        sent = await client.send_code_request(str(phone_number))
        phone_code_hash = getattr(sent, "phone_code_hash", None)

        if logger:
            logger.info("telethon_code_fetch_start")
        code, code_reason = fetch_telegram_login_code_for_telethon(
            adb=adb,
            serial=serial,
            backend=backend,
            logger=logger,
        )
        if not code:
            msg = code_reason or "session_code_not_found"
            if logger:
                logger.warning("Telethon session build failed: %s", msg)
            return False, None, msg

        sign_in_params = inspect.signature(client.sign_in).parameters
        sign_in_kwargs: dict[str, str] = {}
        if "phone" in sign_in_params:
            sign_in_kwargs["phone"] = str(phone_number)
        elif "phone_number" in sign_in_params:
            sign_in_kwargs["phone_number"] = str(phone_number)

        if "code" in sign_in_params:
            sign_in_kwargs["code"] = str(code)
        elif "phone_code" in sign_in_params:
            sign_in_kwargs["phone_code"] = str(code)
        else:
            sign_in_kwargs["code"] = str(code)

        if "phone_code_hash" in sign_in_params:
            if not phone_code_hash:
                msg = "session_phone_code_hash_missing"
                if logger:
                    logger.warning("Telethon session build failed: %s", msg)
                return False, None, msg
            sign_in_kwargs["phone_code_hash"] = str(phone_code_hash)

        await client.sign_in(**sign_in_kwargs)
        session_string = client.session.save()
        if not session_string:
            return False, None, "session_string_empty"
        return True, session_string, None
    except SessionPasswordNeededError:
        msg = "session_password_needed"
        if logger:
            logger.warning("Telethon session build failed: %s", msg)
        return False, None, msg
    except Exception as exc:
        exc_text = str(exc or "")
        exc_low = exc_text.lower()
        if "phone code entered was invalid" in exc_low or "phone code invalid" in exc_low:
            msg = "session_code_invalid_or_stale"
        else:
            msg = f"session_build_failed:{exc}"
        if logger:
            logger.warning(msg)
        return False, None, msg
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass

