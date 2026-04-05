from __future__ import annotations

from app.adb.client import ADBClient
from .start import enter_telegram
from .phone_input import enter_phone_number
from .code_verification import wait_for_code_screen


def start_controller(adb: ADBClient, serial: str | None, logger=None) -> tuple[bool, str | None]:
    """Telegram flow: open app, submit phone, verify next page (SMS code)."""
    if not serial:
        return False, "No ADB serial provided"

    ok, err = enter_telegram(adb=adb, serial=serial, logger=logger)
    if not ok:
        return False, err

    ok, err, phone_key = enter_phone_number(adb=adb, serial=serial, logger=logger)
    if not ok:
        return False, err

    ok, err = wait_for_code_screen(adb=adb, serial=serial, phone_key=phone_key, logger=logger)
    if not ok:
        return False, err

    return True, None
