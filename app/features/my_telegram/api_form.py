from __future__ import annotations

import random
import re
import time
from typing import Tuple

from app.adb.client import ADBClient
from app.features.fivesim.storage import load_current_account_record, update_account_record
from datetime import datetime, timezone
from datetime import timedelta

# Stage 1: API tools link on "Your Telegram Core"
API_TOOLS_COORD = (570, 1247)

# Stage 2: Create new application page
APP_TITLE_COORD = (550, 715)
SHORT_NAME_COORD = (550, 930)
CREATE_BTN_COORD = (250, 675)  # after scrolling to bottom
SWIPE_SCROLL = (500, 1600, 500, 600, 500)  # x1 y1 x2 y2 duration(ms)

# Stage 3: Generated credentials page (best-effort tap before dump)
API_ID_COORD = (550, 720)
API_HASH_COORD = (550, 1000)


def api_form_stub(*, adb: ADBClient | None = None, serial: str | None = None, logger=None) -> tuple[bool, str | None]:
    """
    my.telegram API flow:
    1) Open API development tools
    2) Fill create-application form, scroll, tap Create
    3) Extract api_id / api_hash and save to JSON
    """
    if not adb or not serial:
        if logger:
            logger.info("my.telegram api form stub invoked (no adb/serial, skipped)")
        return False, "no_adb"

    account = load_current_account_record()
    phone_key = account.get("phone_key") if account else None

    app_title_val, short_name_val = _generate_names()

    if not _open_api_dev_tools(adb, serial, logger):
        _mark_creation_status(phone_key, success=False, reason="open_api_tools_failed")
        return False, "open_api_tools_failed"

    if not _fill_create_application_form(adb, serial, app_title_val, short_name_val, logger):
        _mark_creation_status(phone_key, success=False, reason="form_fill_failed")
        return False, "form_fill_failed"
    if not _submit_create_application(adb, serial, logger):
        print("ERROR: create_application_submit_failed")
        _mark_creation_status(phone_key, success=False, reason="submit_failed")
        _mark_api_pending(phone_key, reason="mytelegram_create_app_not_submitted")
        _apply_cooldown(phone_key, seconds=300, stage="short_retry", next_method="http_fallback", last_error="browser_submit_failed")
        _notify_cooldown(phone_key, runtime_name=None, seconds=300, next_method="http_fallback")
        return False, "submit_failed"

    err_popup = _detect_error_popup(adb, serial, logger)
    if err_popup:
        if logger:
            logger.warning("my.telegram browser submit returned ERROR popup")
        _mark_creation_status(phone_key, success=False, reason="browser_error_popup")
        _mark_api_pending(phone_key, reason="browser_error_popup")
        _apply_cooldown(phone_key, seconds=300, stage="short_retry", next_method="http_fallback", last_error="browser_error_popup")
        _notify_cooldown(phone_key, runtime_name=None, seconds=300, next_method="http_fallback")
        return False, "browser_error_popup"

    api_id_val, api_id_reason = _extract_api_value(adb, serial, kind="id", logger=logger)
    if not api_id_val:
        _log_fail("api_id_not_found", logger, api_id_reason)
        _mark_creation_status(phone_key, success=False, reason="api_id_not_found")
        _mark_api_pending(phone_key, reason="api_id_not_found")
        _apply_cooldown(phone_key, seconds=300, stage="short_retry", next_method="http_fallback", last_error="api_id_not_found")
        _notify_cooldown(phone_key, runtime_name=None, seconds=300, next_method="http_fallback")
        return False, "api_id_not_found"

    api_hash_val, api_hash_reason = _extract_api_value(adb, serial, kind="hash", logger=logger)
    if not api_hash_val:
        _log_fail("api_hash_not_found", logger, api_hash_reason)
        _mark_creation_status(phone_key, success=False, reason="api_hash_not_found")
        _mark_api_pending(phone_key, reason="api_hash_not_found")
        _apply_cooldown(phone_key, seconds=300, stage="short_retry", next_method="http_fallback", last_error="api_hash_not_found")
        _notify_cooldown(phone_key, runtime_name=None, seconds=300, next_method="http_fallback")
        return False, "api_hash_not_found"

    if phone_key:
        update_account_record(
            phone_key,
            {
                "my_telegram": {
                    **(account.get("my_telegram", {}) if account else {}),
                    "app_title": app_title_val,
                    "short_name": short_name_val,
                    "api_id": api_id_val,
                    "api_hash": api_hash_val,
                    "platform": "android",
                    "configured": True,
                    "creation_method": "browser",
                    "creation_status": "success",
                    "creation_reason": None,
                    "creation_last_attempt_at": _utc_now(),
                }
            },
        )

    if logger:
        logger.info("app_title filled -> %s", app_title_val)
        logger.info("short_name filled -> %s", short_name_val)
        logger.info("api_id captured -> %s", api_id_val)
        logger.info("api_hash captured -> <hidden>")
        logger.info("mytelegram_api_saved")

    print("[+] my.telegram API created successfully")
    print("[+] API ID and API HASH saved")
    return True, None


# Stage helpers ---------------------------------------------------------------

def _open_api_dev_tools(adb: ADBClient, serial: str, logger=None) -> bool:
    try:
        time.sleep(0.3)
        adb.shell(f"input tap {API_TOOLS_COORD[0]} {API_TOOLS_COORD[1]}", device=serial)
        time.sleep(2.0)
        if logger:
            logger.info("opened API development tools")
        return True
    except Exception as exc:
        if logger:
            logger.debug("api_tools_open_failed: %s", exc)
        return False


def _fill_create_application_form(adb: ADBClient, serial: str, app_title: str, short_name: str, logger=None) -> bool:
    # App title
    try:
        time.sleep(0.3)
        adb.shell(f"input tap {APP_TITLE_COORD[0]} {APP_TITLE_COORD[1]}", device=serial)
        time.sleep(0.3)
        adb.shell(f"input text {_escape(app_title)}", device=serial)
        time.sleep(0.5)
        if logger:
            logger.info("entered app title")
    except Exception as exc:
        if logger:
            logger.debug("app_title_input_failed: %s", exc)
        print("ERROR: app_title_input_failed")
        return False

    # Short name
    try:
        adb.shell(f"input tap {SHORT_NAME_COORD[0]} {SHORT_NAME_COORD[1]}", device=serial)
        time.sleep(0.3)
        adb.shell(f"input text {_escape(short_name)}", device=serial)
        time.sleep(0.5)
        if logger:
            logger.info("entered short name")
    except Exception as exc:
        if logger:
            logger.debug("short_name_input_failed: %s", exc)
        print("ERROR: short_name_input_failed")
        return False

    # Scroll to bottom (two swipes best-effort)
    try:
        x1, y1, x2, y2, dur = SWIPE_SCROLL
        for _ in range(3):
            adb.shell(f"input swipe {x1} {y1} {x2} {y2} {dur}", device=serial)
            time.sleep(0.5)
        if logger:
            logger.info("scrolled to create button")
    except Exception:
        pass

    return True


def _submit_create_application(adb: ADBClient, serial: str, logger=None) -> bool:
    # Already on result page?
    if _detect_api_fields(adb, serial, logger):
        return True
    attempts = 3
    for attempt in range(1, attempts + 1):
        coords = _locate_create_button(adb, serial, logger) or CREATE_BTN_COORD
        try:
            adb.shell(f"input tap {coords[0]} {coords[1]}", device=serial)
            time.sleep(2.0)
        except Exception as exc:
            if logger:
                logger.debug("create_application_tap_failed attempt %s: %s", attempt, exc)
        if _detect_api_fields(adb, serial, logger):
            if logger:
                logger.info("Create Application succeeded after attempt %s", attempt)
            return True
        _scroll_create_button(adb, serial)
    return False


def _extract_api_value(adb: ADBClient, serial: str, *, kind: str, logger=None) -> Tuple[str | None, str | None]:
    """
    Dump UI and extract api_id (numeric) or api_hash (alnum, 16-40 chars).
    """
    try:
        # best-effort focus tap
        if kind == "id":
            adb.shell(f"input tap {API_ID_COORD[0]} {API_ID_COORD[1]}", device=serial)
        else:
            adb.shell(f"input tap {API_HASH_COORD[0]} {API_HASH_COORD[1]}", device=serial)
        time.sleep(0.5)
        adb.shell("uiautomator dump /sdcard/api_dump.xml", device=serial)
        xml = adb.shell("cat /sdcard/api_dump.xml", device=serial) or ""
    except Exception as exc:
        return None, f"dump_failed: {exc}"

    if kind == "id":
        m = re.search(r"\b(\d{5,15})\b", xml)
        return (m.group(1), None) if m else (None, "api_id_not_found")
    if kind == "hash":
        m = re.search(r"\b([A-Za-z0-9]{16,40})\b", xml)
        return (m.group(1), None) if m else (None, "api_hash_not_found")
    return None, "api_capture_failed"


def _detect_api_fields(adb: ADBClient, serial: str, logger=None) -> bool:
    try:
        adb.shell("uiautomator dump /sdcard/api_fields.xml", device=serial)
        xml = adb.shell("cat /sdcard/api_fields.xml", device=serial) or ""
    except Exception as exc:
        if logger:
            logger.debug("api_fields_dump_failed: %s", exc)
        return False
    markers = ["API ID", "api_id", "App api_id", "API HASH", "api_hash"]
    return any(m in xml for m in markers)


def _locate_create_button(adb: ADBClient, serial: str, logger=None) -> Tuple[int, int] | None:
    try:
        adb.shell("uiautomator dump /sdcard/api_create_btn.xml", device=serial)
        xml = adb.shell("cat /sdcard/api_create_btn.xml", device=serial) or ""
    except Exception as exc:
        if logger:
            logger.debug("api_create_btn_dump_failed: %s", exc)
        return None
    pattern = re.compile(r'text="Create application".*?bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"')
    m = pattern.search(xml)
    if not m:
        return None
    x1, y1, x2, y2 = map(int, m.groups())
    return (x1 + x2) // 2, (y1 + y2) // 2


def _scroll_create_button(adb: ADBClient, serial: str):
    try:
        x1, y1, x2, y2, dur = SWIPE_SCROLL
        adb.shell(f"input swipe {x1} {y1} {x2} {y2} {dur}", device=serial)
        time.sleep(0.6)
    except Exception:
        pass


def _detect_error_popup(adb: ADBClient, serial: str, logger=None) -> bool:
    """
    After submit, check for explicit ERROR dialog/popup on the page.
    """
    try:
        adb.shell("uiautomator dump /sdcard/api_error.xml", device=serial)
        xml = adb.shell("cat /sdcard/api_error.xml", device=serial) or ""
    except Exception as exc:
        if logger:
            logger.debug("api_error_dump_failed: %s", exc)
        return False

    if "ERROR" in xml or "Error" in xml or "error" in xml:
        return True
    return False


def _mark_creation_status(phone_key: str | None, *, success: bool, reason: str | None) -> None:
    if not phone_key:
        return
    update_account_record(
        phone_key,
        {
            "my_telegram": {
                "creation_method": "browser",
                "creation_status": "success" if success else "failed",
                "creation_reason": None if success else reason,
                "creation_last_attempt_at": _utc_now(),
                "configured": success,
            }
        },
    )


def _mark_api_pending(phone_key: str | None, reason: str) -> None:
    if not phone_key:
        return
    update_account_record(
        phone_key,
        {
            "state": "MYTG_API_FORM_PENDING",
            "partial_reason": reason,
            "preserve": True,
            "rescue_needed": True,
        },
    )


def _apply_cooldown(phone_key: str | None, *, seconds: int, stage: str, next_method: str, last_error: str | None = None):
    if not phone_key:
        return
    now = datetime.now(timezone.utc)
    until = now + timedelta(seconds=seconds)
    update_account_record(
        phone_key,
        {
            "my_telegram": {
                "cooldown_until": until.isoformat(),
                "cooldown_stage": stage,
                "next_retry_method": next_method,
                "last_error": last_error,
                "last_retry_at": now.isoformat(),
            }
        },
    )


def _notify_cooldown(phone_key: str | None, runtime_name: str | None, seconds: int, next_method: str):
    if not phone_key:
        return
    from app.features.fivesim.storage import load_current_account_record
    account = load_current_account_record() or {}
    runtime = runtime_name or account.get("runtime_name")
    msg = (
        "This preserved instance has entered a my.telegram cooling period.\n"
        f"Next retry method: {next_method}\n"
        f"Retry after: {seconds} seconds\n"
        f"Runtime preserved: {runtime or 'unknown'}"
    )
    print(msg)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


# Utility ---------------------------------------------------------------------

def _escape(text: str) -> str:
    return text.replace(" ", "%s")


def _generate_names() -> tuple[str, str]:
    words = [
        "telegram", "core", "notify", "sync", "cloud", "bot", "link",
        "secure", "connect", "signal", "delta", "nova", "pulse", "bridge",
        "relay", "orbit", "matrix", "stream", "gateway", "reactor"
    ]
    w1, w2 = random.sample(words, 2)
    app_title = f"{w1.capitalize()}{w2.capitalize()}"
    short_name = f"{w1[:6]}{w2[:6]}"
    return app_title, short_name


def _log_fail(msg: str, logger, reason: str | None):
    if logger:
        logger.warning("%s: %s", msg, reason or "")
