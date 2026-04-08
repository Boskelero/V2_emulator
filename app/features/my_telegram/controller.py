from __future__ import annotations

from datetime import datetime, timezone

from app.features.fivesim.storage import load_current_account_record, update_account_record
from app.features.my_telegram.login_page import open_and_submit_phone
from app.features.telegram.flow.mytelegram_code import fetch_login_code_from_telegram
from app.features.my_telegram.http_fallback import run_http_fallback


def _resolve_installed_pkg(*, adb, serial: str, logger=None) -> str:
    """
    Prefer installed official Telegram package; fall back to web if only that exists.
    """
    try:
        out = adb.shell("pm list packages org.telegram.messenger", device=serial) or ""
        if "org.telegram.messenger" in out:
            return "org.telegram.messenger"
    except Exception as exc:
        if logger:
            logger.debug("pm list packages telegram failed: %s", exc)

    try:
        out_web = adb.shell("pm list packages org.telegram.messenger.web", device=serial) or ""
        if "org.telegram.messenger.web" in out_web:
            return "org.telegram.messenger.web"
    except Exception:
        pass
    return "org.telegram.messenger"


def start_my_telegram_flow(*, backend=None, instance_name=None, adb=None, serial=None, logger=None) -> bool:
    """
    my.telegram login phase:
    - open Chrome to my.telegram
    - submit phone number
    - wait for confirmation message
    - fetch Telegram code and paste back
    """
    if logger:
        logger.info(
            "Starting my.telegram login backend=%s instance=%s serial=%s",
            getattr(backend, "name", None) or "ldplayer",
            instance_name,
            serial,
        )
    if not adb or not serial:
        print("ERROR: No ADB connection for my.telegram.")
        return False

    account = load_current_account_record() or {}
    phone_number = account.get("phone_number")
    phone_key = account.get("phone_key")
    if not phone_number:
        print("ERROR: No current account/phone number. Acquire number first.")
        return False

    url = "https://my.telegram.org"
    ok, reason = open_and_submit_phone(url, phone_number, adb=adb, serial=serial, logger=logger)
    if not ok:
        print(f"my.telegram phone submit failed (reason={reason}).")
        return False

    pkg = _resolve_installed_pkg(adb=adb, serial=serial, logger=logger)

    ok_code, code, code_reason = fetch_login_code_from_telegram(
        adb=adb,
        serial=serial,
        phone_key=phone_key,
        logger=logger,
        backend=backend,
        instance_name=instance_name,
        package=pkg,
    )
    if not ok_code:
        print(f"my.telegram code fetch failed (reason={code_reason}).")
        return False

    print(f"my.telegram login complete. Code: {code}")
    return True

