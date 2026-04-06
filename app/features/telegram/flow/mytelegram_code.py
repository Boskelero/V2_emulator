from __future__ import annotations

import re
import time
from typing import Optional, Tuple
from app.features.fivesim.storage import load_current_account_record, update_account_record

from app.adb.client import ADBClient


def fetch_login_code_from_telegram(*, adb: ADBClient, serial: str | None, phone_key: str | None = None, logger=None) -> Tuple[bool, Optional[str], Optional[str]]:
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

    if not _save_mytelegram_code(phone_key, code, logger):
        return False, None, "mytelegram_code_save_failed"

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
        print('Sleep 2.3')
        time.sleep(2.3)  # settle
        adb.shell("uiautomator dump /sdcard/tg_check.xml", device=serial)
        xml = adb.shell("cat /sdcard/tg_check.xml", device=serial) or ""
        on_list = "Search Chats" in xml

        adb.shell("input tap 550 520", device=serial)  # provided chat row coords
        time.sleep(1.2)

        adb.shell("uiautomator dump /sdcard/tg_check2.xml", device=serial)
        xml2 = adb.shell("cat /sdcard/tg_check2.xml", device=serial) or ""
        still_on_list = "Search Chats" in xml2
        if still_on_list:
            # one retry only
            adb.shell("input tap 550 520", device=serial)
            time.sleep(1.0)
            adb.shell("uiautomator dump /sdcard/tg_check3.xml", device=serial)
            xml3 = adb.shell("cat /sdcard/tg_check3.xml", device=serial) or ""
            still_on_list = "Search Chats" in xml3
        return not still_on_list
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
        return False, "mytelegram_code_extract_failed"
    if not _is_valid_code(code):
        if logger:
            logger.warning("mytelegram_code_invalid: %s", code)
        return False, "mytelegram_code_invalid"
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
    """
    Extract my.telegram confirmation code from chat XML.
    - prefer tokens near code-related phrases
    - prefer alphanumeric with both letters and digits
    - avoid short numeric-only junk
    """
    lines = xml.splitlines()
    code_lines = [ln for ln in lines if any(k in ln.lower() for k in ("code", "telegram"))]
    candidates: list[str] = []
    token_re = re.compile(r"\b([A-Za-z0-9]{4,32})\b")
    for ln in code_lines:
        for m in token_re.findall(ln):
            candidates.append(m)
    if logger:
        logger.info("my.telegram code candidates found: %d", len(candidates))
    best = _select_best_candidate(candidates)
    if best and logger:
        logger.info("my.telegram selected code candidate: %s", best)
    return best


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


def _save_mytelegram_code(phone_key: str | None, code: str, logger=None) -> bool:
    if not phone_key:
        return False
    try:
        current = load_current_account_record() or {}
        mt = current.get("my_telegram", {}) if current else {}
        mt.update(
            {
                "confirmation_code": code,
                "confirmation_code_received": True,
                "confirmation_code_received_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
        )
        update_account_record(phone_key, {"my_telegram": mt})
        # verify saved value
        verify = load_current_account_record() or {}
        saved = (verify.get("my_telegram") or {}).get("confirmation_code")
        if saved != code:
            if logger:
                logger.warning("mytelegram_code_mismatch: extracted=%s saved=%s", code, saved)
            return False
        if logger:
            logger.info("mytelegram confirmation code saved")
        return True
    except Exception as exc:
        if logger:
            logger.debug("mytelegram code save failed: %s", exc)
        return False


def _is_valid_code(code: str) -> bool:
    if not code or len(code) < 4:
        return False
    # avoid short numeric-only tokens like "1080"
    if code.isdigit() and len(code) < 6:
        return False
    return True


def _select_best_candidate(candidates: list[str]) -> Optional[str]:
    if not candidates:
        return None
    def score(tok: str) -> tuple:
        has_letter = any(c.isalpha() for c in tok)
        has_digit = any(c.isdigit() for c in tok)
        length = len(tok)
        return (
            int(has_letter and has_digit),  # prefer mixed
            length,  # prefer longer
            int(has_letter),  # then letters
        )
    best = max(candidates, key=score)
    return best
