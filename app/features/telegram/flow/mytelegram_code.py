from __future__ import annotations

import re
import time
from typing import Optional, Tuple

from app.adb.client import ADBClient


def fetch_login_code_from_telegram(*, adb: ADBClient, serial: str | None, logger=None) -> Tuple[bool, Optional[str], Optional[str]]:
    """
    Open the official 'Telegram' chat and extract the my.telegram web login code.
    Returns (ok, code, reason).
    """
    if not serial:
        return False, None, "no_serial"

    _dismiss_common_popups(adb=adb, serial=serial, logger=logger)

    if not _open_official_chat(adb=adb, serial=serial, logger=logger):
        return False, None, "chat_not_found"

    code = _extract_code(adb=adb, serial=serial, logger=logger)
    if not code:
        return False, None, "code_not_found"
    return True, code, None


def _open_official_chat(*, adb: ADBClient, serial: str, logger=None) -> bool:
    """
    From the chat list, tap the official 'Telegram' chat using uiautomator dump text match.
    """
    try:
        adb.shell("uiautomator dump /sdcard/tg_list.xml", device=serial)
        xml = adb.shell("cat /sdcard/tg_list.xml", device=serial) or ""



    except Exception as exc:
        if logger:
            logger.debug("uiautomator dump (chat list) failed: %s", exc)
        return False

    bounds = _find_bounds_for_text(xml, "Telegram")
    if not bounds:
        if logger:
            logger.info("Official Telegram chat not found in chat list dump.")
        return False

    x, y = _center(bounds)
    # Allow a moment for UI to settle before tapping.
    time.sleep(1.0)
    try:
        adb.shell(f"input tap {x} {y}", device=serial)
        time.sleep(1.2)
        # Verify we left the list; if still on list, tap once more.
        adb.shell("uiautomator dump /sdcard/tg_list_check.xml", device=serial)
        check_xml = adb.shell("cat /sdcard/tg_list_check.xml", device=serial) or ""
        # If still on list, optionally a second tap happens elsewhere; removed mandatory fallback.
        return True
    except Exception as exc:
        if logger:
            logger.debug("tap Telegram chat failed: %s", exc)
        return False


def _extract_code(*, adb: ADBClient, serial: str, logger=None) -> Optional[str]:
    """
    Read latest message in the opened Telegram chat and extract the web login code.
    """
    try:
        # Ensure the Telegram chat is open (tap the row area)
        adb.shell("input tap 500 525", device=serial)
        time.sleep(1.2)

        # Dump chat view after opening
        adb.shell("uiautomator dump /sdcard/tg_chat.xml", device=serial)
        xml = adb.shell("cat /sdcard/tg_chat.xml", device=serial) or ""

    except Exception as exc:
        if logger:
            logger.debug("uiautomator dump (chat) failed: %s", exc)
        return None

    # Primary: phrase-based capture
    pattern_phrase = re.compile(r"login code[:\\s]+([A-Za-z0-9]{4,})", re.IGNORECASE)
    m = pattern_phrase.search(xml)
    if m:
        code = m.group(1)
        if logger:
            logger.info("login code extracted via phrase pattern: %s", code)
        return code

    # Fallback: find line after login code phrase
    lines = [ln.strip() for ln in xml.splitlines() if ln.strip()]
    for idx, line in enumerate(lines):
        if "login code" in line.lower():
            # next non-empty token line
            for nxt in lines[idx + 1 : idx + 4]:
                token = _extract_token(nxt)
                if token:
                    if logger:
                        logger.info("login code extracted via next-line token: %s", token)
                    return token

    if logger:
        logger.info("login code not found in chat dump.")
    return None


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


def _extract_token(text: str) -> Optional[str]:
    m = re.search(r"\b([A-Za-z0-9]{4,})\b", text)
    return m.group(1) if m else None


def _find_bounds_for_text(xml: str, needle: str):
    """
    Return bounds tuple (x1,y1,x2,y2) for first node whose text contains needle (case-sensitive match).
    """
    # Look for text="...needle..." bounds="[x1,y1][x2,y2]"
    pattern = re.compile(rf'text="[^"]*{re.escape(needle)}[^"]*".*?bounds="\\[(\\d+),(\\d+)\\]\\[(\\d+),(\\d+)\\]"')
    m = pattern.search(xml)
    if not m:
        return None
    return tuple(int(g) for g in m.groups())


def _center(bounds) -> tuple[int, int]:
    x1, y1, x2, y2 = bounds
    return (x1 + x2) // 2, (y1 + y2) // 2


def _contains_text(xml: str, text: str) -> bool:
    return text.lower() in (xml or "").lower()
