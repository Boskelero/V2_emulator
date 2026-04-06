from __future__ import annotations
import random
import string
import time
from app.adb.client import ADBClient
from app.features.fivesim.storage import load_current_account_record, update_account_record


def api_form_stub(*, adb: ADBClient | None = None, serial: str | None = None, logger=None):
    """
    Minimal coordinate-driven stub for the my.telegram API form screen.
    Generates random app title / short name, inputs them, and stores them in the active account JSON.
    """
    if not adb or not serial:
        if logger:
            logger.info("my.telegram api form stub invoked (no adb/serial, skipped)")
        return False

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
    api_id_field = adb.shell("input tap 570 715", device=serial)
    time.sleep(1.0)

    # App api_hash field (tap only placeholder)
    time.sleep(0.3)
    api_hash_field = adb.shell("input tap 570 1000", device=serial)
    time.sleep(1.0)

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
                }
            },
        )

    if logger:
        logger.info("my.telegram api form stub invoked")
        logger.info("Go to API development tools (570,1247) -> %s", (go_to_api_tools or '').strip())
        logger.info("api_id tap (570,715) -> %s", (api_id_field or '').strip())
        logger.info("api_hash tap (570,1000) -> %s", (api_hash_field or '').strip())
        logger.info("app_title filled (570,1278) -> %s", app_title_val)
        logger.info("short_name filled (570,1500) -> %s", short_name_val)
    return True


def _rand(n: int) -> str:
    return ''.join(random.choices(string.ascii_lowercase + string.digits, k=n))


def _escape(text: str) -> str:
    # adb input text uses %s for space; keep alnum so no spaces expected
    return text.replace(" ", "%s")
