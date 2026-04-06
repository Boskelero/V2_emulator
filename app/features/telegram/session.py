from __future__ import annotations

import datetime
import sys
from typing import Optional, Tuple

from app.features.fivesim.storage import load_current_account_record, update_account_record


def create_session(*, provider: Optional[str] = None, logger=None) -> bool:
    """
    Create a Telegram session (currently Pyrogram StringSession only).
    Returns True on success, False otherwise.
    """
    account = load_current_account_record() or {}
    phone = account.get("phone_number")
    mt = account.get("my_telegram") or {}
    api_id = mt.get("api_id")
    api_hash = mt.get("api_hash")

    if not phone:
        _print("ERROR: missing phone number.", logger, "missing_phone")
        return False
    if not api_id:
        _print("ERROR: missing api_id.", logger, "missing_api_id")
        return False
    if not api_hash:
        _print("ERROR: missing api_hash.", logger, "missing_api_hash")
        return False

    session_block = account.get("session") or {}
    if session_block.get("value"):
        ans = input("Session already exists. Replace? [y/N]: ").strip().lower()
        if ans not in {"y", "yes"}:
            print("Skipped; existing session kept.")
            return False

    provider_choice = provider or _ask_provider()
    if provider_choice == "telethon":
        print("Telethon session creation is not implemented yet.")
        return False
    if provider_choice != "pyrogram":
        print("Unknown provider.")
        return False

    ok, session_string, reason = _create_pyrogram_session(phone, api_id, api_hash, logger)
    if not ok or not session_string:
        _print(f"ERROR: session creation failed ({reason or 'unknown'}).", logger, "session_create_failed")
        return False

    update_account_record(
        account.get("phone_key", phone.lstrip("+")),
        {
            "session": {
                "provider": "pyrogram",
                "format": "string_session",
                "value": session_string,
                "created_at": datetime.datetime.utcnow().isoformat(),
            }
        },
    )

    short_preview = session_string[:6] + "..." + session_string[-4:] if len(session_string) > 12 else session_string
    print("[+] Telegram session created successfully")
    print("    Provider: pyrogram")
    print("    Format: string_session")
    print(f"    Preview: {short_preview}")
    return True


def _ask_provider() -> str:
    print("[1] Pyrogram (default)")
    print("[2] Telethon (not implemented)")
    choice = input("Select session provider [1]: ").strip()
    if choice == "2":
        return "telethon"
    return "pyrogram"


def _create_pyrogram_session(phone: str, api_id: int | str, api_hash: str, logger=None) -> Tuple[bool, Optional[str], Optional[str]]:
    try:
        from pyrogram import Client
        from pyrogram.session import StringSession
        from pyrogram.errors import PhoneCodeInvalid, PasswordHashInvalid, RPCError
    except Exception as exc:  # pragma: no cover - import guard
        return False, None, f"pyrogram_not_available: {exc}"

    try:
        client = Client(
            StringSession(),
            api_id=int(api_id),
            api_hash=api_hash,
            phone_number=phone,
            in_memory=True,
        )
        client.start(phone_number=phone)
        session_string = client.export_session_string()
        client.stop()
        return True, session_string, None
    except PhoneCodeInvalid:
        return False, None, "tg_code_invalid"
    except PasswordHashInvalid:
        return False, None, "tg_password_required"
    except RPCError as exc:
        return False, None, f"tg_rpc_error:{exc}"
    except Exception as exc:  # pragma: no cover
        if logger:
            logger.debug("pyrogram session exception: %s", exc)
        return False, None, "session_create_failed"


def _print(msg: str, logger, reason: str) -> None:
    print(msg)
    if logger:
        logger.info(msg + f" reason={reason}")
