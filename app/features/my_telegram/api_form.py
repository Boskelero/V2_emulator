from __future__ import annotations
import random
import string
import time
from app.adb.client import ADBClient
from app.features.fivesim.storage import load_current_account_record, update_account_record
import re


def api_form_stub(*, adb: ADBClient | None = None, serial: str | None = None, logger=None):
    """
    Minimal coordinate-driven stub for the my.telegram API form screen.
    Generates random app title / short name, inputs them, and stores them in the active account JSON.
    """
    if not adb or not serial:
        if logger:
            logger.info("my.telegram api form stub invoked (no adb/serial, skipped)")
        return False

    print('STarting api_form_stub')
    account = load_current_account_record()
    phone_key = account.get("phone_key") if account else None

    # Generate random title and short name
    app_title_val = f"TGApp{_rand(5)}"
    short_name_val = f"tg{_rand(6)}"

    # Go to API development tools
    time.sleep(0.5)
    go_to_api_tools = adb.shell("input tap 570 1247", device=serial)
    time.sleep(1.5)

    # App api_id field (tap only placeholder)
    time.sleep(0.5)
    adb.shell("input tap 500 725", device=serial)  # requested coords
    time.sleep(1.0)
    api_id_val, api_id_reason = _extract_api_value(adb, serial, kind="id", logger=logger)
    if not api_id_val:
        if logger:
            logger.warning("api_id_not_found: %s", api_id_reason or "")
        print("ERROR: api_id_not_found")
        return False

    # App api_hash field (tap only placeholder)
    time.sleep(0.3)
    adb.shell("input tap 500 1000", device=serial)  # requested coords
    time.sleep(1.0)
    api_hash_val, api_hash_reason = _extract_api_value(adb, serial, kind="hash", logger=logger)
    if not api_hash_val:
        if logger:
            logger.warning("api_hash_not_found: %s", api_hash_reason or "")
        print("ERROR: api_hash_not_found")
        return False

    # App title field + text
    time.sleep(0.3)
    adb.shell("input tap 570 1278", device=serial)
    time.sleep(0.3)
    adb.shell(f"input text {_escape(app_title_val)}", device=serial)
    time.sleep(0.8)

    # Short name field + text
    time.sleep(0.3)
    adb.shell("input tap 570 1500", device=serial)
    time.sleep(0.3)
    adb.shell(f"input text {_escape(short_name_val)}", device=serial)
    time.sleep(0.8)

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
                    "configured": True,
                }
            },
        )

    if logger:
        logger.info("my.telegram api form stub invoked")
        logger.info("Go to API development tools (570,1247) -> %s", (go_to_api_tools or '').strip())
        logger.info("api_id captured -> %s", api_id_val)
        logger.info("api_hash captured -> %s", api_hash_val)
        logger.info("app_title filled (570,1278) -> %s", app_title_val)
        logger.info("short_name filled (570,1500) -> %s", short_name_val)
    print("[+] my.telegram API created successfully")
    print(f"    API ID: {api_id_val}")
    print(f"    API HASH: {api_hash_val}")
    return True


def _rand(n: int) -> str:
    return ''.join(random.choices(string.ascii_lowercase + string.digits, k=n))


def _escape(text: str) -> str:
    # adb input text uses %s for space; keep alnum so no spaces expected
    return text.replace(" ", "%s")


def _extract_api_value(adb: ADBClient, serial: str, *, kind: str, logger=None) -> tuple[str | None, str | None]:
    """
    Dump UI and extract api_id (numeric) or api_hash (alnum, 16-40 chars).
    """
    try:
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
