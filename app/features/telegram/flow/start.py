from __future__ import annotations

import time
from app.adb.client import ADBClient


def enter_telegram(adb: ADBClient, serial: str | None, logger=None) -> tuple[bool, str | None]:
    """Tap the Start Messaging button on Telegram's first page (simple stub)."""
    if not serial:
        return False, "No ADB serial provided"

    print("Telegram: tapping Start Messaging...")
    time.sleep(0.3)

    start_messaging = adb.shell("input tap 500 1650", device=serial)
    time.sleep(0.5)

    time.sleep(0.3)
    allow_receive_calls = adb.shell("input tap 850 1350", device=serial)
    time.sleep(0.5)


    time.sleep(0.3)
    allow_telegram_manage_calls = adb.shell("input tap 800 1135", device=serial)
    time.sleep(0.5)


    time.sleep(0.3)
    allow_telegram_manage_calls = adb.shell("input tap 800 1135", device=serial)
    time.sleep(0.5)


    if logger:
        logger.info("Telegram start tap (500,1650) -> %s", (start_messaging or "").strip())
        logger.info("Allow calls tap (850,1350) -> %s", (allow_receive_calls or "").strip())
        logger.info("Allow manage calls tap (800,1135) -> %s", (allow_telegram_manage_calls or "").strip())

    return True, None
