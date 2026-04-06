from __future__ import annotations

import random
import re
import time
from typing import Tuple

from app.adb.client import ADBClient
from app.features.fivesim.storage import load_current_account_record, update_account_record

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


def api_form_stub(*, adb: ADBClient | None = None, serial: str | None = None, logger=None) -> bool:
    """
    my.telegram API flow:
    1) Open API development tools
    2) Fill create-application form, scroll, tap Create
    3) Extract api_id / api_hash and save to JSON
    """
    if not adb or not serial:
        if logger:
            logger.info("my.telegram api form stub invoked (no adb/serial, skipped)")
        return False

    account = load_current_account_record()
    phone_key = account.get("phone_key") if account else None

    app_title_val, short_name_val = _generate_names()

    if not _open_api_dev_tools(adb, serial, logger):
        print("ERROR: api_tools_open_failed")
        return False

    if not _fill_create_application_form(adb, serial, app_title_val, short_name_val, logger):
        return False
    if not _submit_create_application(adb, serial, logger):
        print("ERROR: create_application_tap_failed")
        return False

    api_id_val, api_id_reason = _extract_api_value(adb, serial, kind="id", logger=logger)
    if not api_id_val:
        _log_fail("api_id_not_found", logger, api_id_reason)
        return False

    api_hash_val, api_hash_reason = _extract_api_value(adb, serial, kind="hash", logger=logger)
    if not api_hash_val:
        _log_fail("api_hash_not_found", logger, api_hash_reason)
        return False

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
                }
            },
        )

    if logger:
        logger.info("app_title filled -> %s", app_title_val)
        logger.info("short_name filled -> %s", short_name_val)
        logger.info("api_id captured -> %s", api_id_val)
        logger.info("api_hash captured -> %s", api_hash_val)

    print("[+] my.telegram API created successfully")
    print("[+] API ID and API HASH saved")
    return True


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
    try:
        adb.shell(f"input tap {CREATE_BTN_COORD[0]} {CREATE_BTN_COORD[1]}", device=serial)
        time.sleep(2.5)
        if logger:
            logger.info("clicked create application")
        return True
    except Exception as exc:
        if logger:
            logger.debug("create_application_tap_failed: %s", exc)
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
