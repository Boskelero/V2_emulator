from __future__ import annotations

import re
import time
from typing import Optional, Tuple
from app.features.fivesim.storage import load_current_account_record, update_account_record

from app.adb.client import ADBClient
from app.features.telegram.config import load_telegram_config
from app.features.telegram.installer import launch_telegram


def fetch_login_code_from_telegram(
    *,
    adb: ADBClient,
    serial: str | None,
    phone_key: str | None = None,
    logger=None,
    backend=None,
    instance_name: str | None = None,
    package: str | None = None,
) -> Tuple[bool, Optional[str], Optional[str]]:
    """
    Open the Telegram chat (fixed coords), extract the web login code,
    return to the existing my.telegram page, and paste the code.
    Returns (ok, code, reason).
    """
    if not serial:
        return False, None, "no_serial"

    resolved_pkg = package
    if not resolved_pkg:
        cfg_pkg = None
        try:
            cfg_pkg = load_telegram_config().package
        except Exception:
            cfg_pkg = None
        resolved_pkg = cfg_pkg or "org.telegram.messenger"

    if logger:
        logger.info("mytelegram: ensure telegram foreground (pkg=%s)", resolved_pkg)
    if not _ensure_telegram_foreground(
        adb=adb,
        serial=serial,
        logger=logger,
        backend=backend,
        instance_name=instance_name,
        package=resolved_pkg,
    ):
        if logger:
            logger.info("mytelegram: telegram foreground failed")
        return False, None, "telegram_launch_failed"

    _dismiss_common_popups(adb=adb, serial=serial, logger=logger)

    if logger:
        logger.info("mytelegram: open chat by coords")
    if not _open_chat_by_coords(adb=adb, serial=serial, logger=logger):
        if logger:
            logger.info("mytelegram: chat_open_failed")
        return False, None, "chat_open_failed"

    if logger:
        logger.info("mytelegram: begin code extraction retries")
    code_ok = False
    code = None
    for attempt in range(1, 4):
        code_ok, code = _tap_and_extract_code(adb=adb, serial=serial, logger=logger)
        if code_ok and code:
            break
        if logger:
            logger.info("mytelegram: code attempt %s failed (%s); retrying after delay", attempt, code or "none")
        time.sleep(2.0)
    if not code_ok or not code:
        return False, None, code or "code_not_found"
    if logger:
        logger.info("mytelegram: code extracted %s", code)

    if not _save_mytelegram_code(phone_key, code, logger):
        if logger:
            logger.info("mytelegram: save code failed")
        return False, None, "mytelegram_code_save_failed"

    if logger:
        logger.info("mytelegram: returning to browser")
    if not _return_to_existing_mytelegram(adb=adb, serial=serial, logger=logger):
        if logger:
            logger.info("mytelegram: browser_return_failed")
        return False, None, "browser_return_failed"

    if logger:
        logger.info("mytelegram: pasting code into browser")
    if not _paste_code_into_mytelegram(adb=adb, serial=serial, code=code, logger=logger):
        if logger:
            logger.info("mytelegram: paste_back_failed")
        return False, None, "paste_back_failed"

    if logger:
        logger.info("mytelegram: login flow completed")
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
    Valid codes:
      - 5-8 digit numeric (common Telegram pattern)
      - 6-16 alphanumeric containing at least one digit and one letter
    Reject generic words (notifications, message, telegram, code, confirmation, login).
    """
    lines = xml.splitlines()
    code_lines = [ln for ln in lines if any(k in ln.lower() for k in ("code", "telegram"))]
    candidates: list[str] = []
    token_re = re.compile(r"\b([A-Za-z0-9]{4,32})\b")
    for ln in code_lines:
        for m in token_re.findall(ln):
            candidates.append(m)
    filtered = [c for c in candidates if _is_valid_code(c)]
    if logger:
        logger.info("my.telegram code candidates found: %d filtered: %d", len(candidates), len(filtered))
    best = _select_best_candidate(filtered)
    if best and logger:
        logger.info("my.telegram selected code candidate: %s", best)
    return best


def _select_best_candidate(candidates: list[str]) -> Optional[str]:
    """
    Heuristic selector for confirmation code:
    - prefer 5-8 digit numeric codes (common Telegram pattern)
    - then 6-12 alphanumeric containing both letters and digits
    - else longest candidate
    """
    if not candidates:
        return None

    numeric = [c for c in candidates if c.isdigit() and 5 <= len(c) <= 8]
    if numeric:
        return numeric[0]

    alnum = [c for c in candidates if 6 <= len(c) <= 12 and any(ch.isdigit() for ch in c) and any(ch.isalpha() for ch in c)]
    if alnum:
        return alnum[0]

    return max(candidates, key=len)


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


def _ensure_telegram_foreground(*, adb: ADBClient, serial: str, logger=None, backend=None, instance_name: str | None = None, package: str | None = None) -> bool:
    cfg = load_telegram_config()
    pkg = package or cfg.package or "org.telegram.messenger"
    launcher_activity = cfg.launcher_activity or f"{pkg}/.DefaultIcon"

    try:
        # Try focused activity check first
        adb.shell("uiautomator dump /sdcard/tg_focus.xml", device=serial)
        xml = adb.shell("cat /sdcard/tg_focus.xml", device=serial) or ""
        if pkg in xml:
            return True
    except Exception:
        pass

    # Explicitly launch Telegram
    try:
        if backend and instance_name:
            try:
                launch_telegram(
                    backend=backend,
                    instance_name=instance_name,
                    config=cfg,
                    serial=serial,
                    logger=logger,
                    package_override=pkg,
                )
            except Exception as exc:
                if logger:
                    logger.debug("telegram launch via backend failed: %s", exc)
        else:
            # adb direct launch
            adb.shell(f"am start -n {launcher_activity}", device=serial)
    except Exception as exc:
        if logger:
            logger.debug("telegram launch failed: %s", exc)
        # fallback monkey
        try:
            adb.shell(f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1", device=serial)
        except Exception:
            pass

    time.sleep(2.0)
    try:
        adb.shell("uiautomator dump /sdcard/tg_focus2.xml", device=serial)
        xml2 = adb.shell("cat /sdcard/tg_focus2.xml", device=serial) or ""
        if pkg in xml2:
            return True
    except Exception:
        pass
    return False


def _save_mytelegram_code(phone_key: str | None, code: str, logger=None) -> bool:
    if not phone_key:
        return False
    if not _is_valid_code(code):
        if logger:
            logger.warning("refusing to save invalid my.telegram code: %s", code)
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
    code_low = code.lower()
    blacklist = {"notifications", "notification", "message", "messages", "telegram", "code", "confirmation", "login"}
    if code_low in blacklist:
        return False
    if not re.fullmatch(r"[A-Za-z0-9]+", code):
        return False
    if code.isdigit():
        return 5 <= len(code) <= 8
    if code.isalpha():
        return False
    # mixed alphanumeric
    return 6 <= len(code) <= 16 and any(ch.isdigit() for ch in code) and any(ch.isalpha() for ch in code)


