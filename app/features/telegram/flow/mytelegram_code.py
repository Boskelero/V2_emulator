from __future__ import annotations

import re
import time
from typing import Optional, Tuple

from app.adb.client import ADBClient


def fetch_login_code_from_telegram(*, adb: ADBClient, serial: str | None, logger=None) -> Tuple[bool, Optional[str], Optional[str]]:
    """
    Open the Telegram chat (fixed coords), extract the web login code,
    return to the existing my.telegram page, and paste the code.
    Returns (ok, code, reason).
    """
    if not serial:
        return False, None, "no_serial"

    _dismiss_common_popups(adb=adb, serial=serial, logger=logger)

    if not _open_chat_by_coords(adb=adb, serial=serial, logger=logger):
        return False, None, "chat_open_failed"

    code_ok, code = _tap_and_extract_code(adb=adb, serial=serial, logger=logger)
    if not code_ok or not code:
        return False, None, code or "code_not_found"

    if not _return_to_existing_mytelegram(adb=adb, serial=serial, logger=logger):
        return False, None, "browser_return_failed"

    if not _paste_code_into_mytelegram(adb=adb, serial=serial, code=code, logger=logger):
        return False, None, "paste_back_failed"

    return True, code, None


def _open_chat_by_coords(*, adb: ADBClient, serial: str, logger=None) -> bool:
    """
    Open the Telegram chat using fixed coordinates (no text matching).
    """
    try:
        adb.shell("input tap 550 520", device=serial)  # provided chat row coords
        time.sleep(1.2)
        # simple re-tap once if still on list (best-effort)
        adb.shell("uiautomator dump /sdcard/tg_check.xml", device=serial)
        xml = adb.shell("cat /sdcard/tg_check.xml", device=serial) or ""
        if "Search Chats" in xml:
            adb.shell("input tap 550 520", device=serial)
            time.sleep(1.0)
        return True
    except Exception as exc:
        if logger:
            logger.debug("chat open tap failed: %s", exc)
        return False


def _tap_and_extract_code(*, adb: ADBClient, serial: str, logger=None) -> Tuple[bool, Optional[str]]:
    """
    Tap the known message area and extract the login code from the chat dump.
    """
    try:
        adb.shell("input tap 190 1112", device=serial)  # provided code/message area coords
        time.sleep(1.0)
        adb.shell("uiautomator dump /sdcard/tg_chat.xml", device=serial)
        xml = adb.shell("cat /sdcard/tg_chat.xml", device=serial) or ""
    except Exception as exc:
        if logger:
            logger.debug("code tap or dump failed: %s", exc)
        return False, "code_tap_failed"

    code = _extract_code_from_xml(xml, logger)
    if not code:
        return False, "code_not_found"
    return True, code


def _dismiss_common_popups(*, adb: ADBClient, serial: str, logger=None) -> None:
    """
    Best-effort taps to clear small permission dialogs that sometimes appear on launch.
    Kept here so launch stays clean; runs once before chat navigation.
    """
    try:
        # Allow contacts / small dialogs (coordinates tuned for LDPlayer)
        for tap in ("850 1435", "800 1165", "800 1165"):
            adb.shell(f"input tap {tap}", device=serial)
            time.sleep(0.4)
        if logger:
            logger.info("telegram popups cleared (best-effort)")
    except Exception as exc:
        if logger:
            logger.debug("popup clear failed: %s", exc)


def _extract_code_from_xml(xml: str, logger=None) -> Optional[str]:
    # look for a 4-8 digit code or alnum token near "login code"
    m = re.search(r"login code[:\s]+([A-Za-z0-9]{4,})", xml, re.IGNORECASE)
    if m:
        return m.group(1)
    m = re.search(r"\b([0-9]{4,8})\b", xml)
    if m:
        return m.group(1)
    return None


def _return_to_existing_mytelegram(*, adb: ADBClient, serial: str, logger=None) -> bool:
    """
    Bring the existing my.telegram browser task to foreground without opening a new tab.
    """
    try:
        adb.shell("input keyevent 187", device=serial)  # APP_SWITCH
        time.sleep(0.5)
        adb.shell("input tap 200 400", device=serial)  # select previous task card
        time.sleep(1.0)
        return True
    except Exception as exc:
        if logger:
            logger.debug("return to my.telegram failed: %s", exc)
        return False


def _paste_code_into_mytelegram(*, adb: ADBClient, serial: str, code: str, logger=None) -> bool:
    """
    Focus the existing confirmation code field in my.telegram and type the code.
    """
    try:
        adb.shell("input tap 540 780", device=serial)  # code field area
        time.sleep(0.3)
        for _ in range(10):
            adb.shell("input keyevent 67", device=serial)
        adb.shell(f"input text {code}", device=serial)
        time.sleep(0.5)

        # Tap Sign In
        adb.shell("input tap 200 1850", device=serial)
        time.sleep(1.5)
        return True
    except Exception as exc:
        if logger:
            logger.debug("paste code into my.telegram failed: %s", exc)
        return False
