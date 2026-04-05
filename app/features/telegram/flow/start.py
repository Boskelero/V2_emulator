from __future__ import annotations

import time
from app.adb.client import ADBClient


def enter_telegram(adb: ADBClient, serial: str | None, logger=None) -> tuple[bool, str | None]:
    """Tap the Start Messaging button on Telegram's first page (simple stub)."""
    if not serial:
        return False, "No ADB serial provided"

    print("Telegram: tapping Start Messaging...")
    time.sleep(0.3)

    tap_conn = adb.shell("input tap 500 1650", device=serial)
    time.sleep(0.5)

    if logger:
        logger.info("Telegram start tap (500,1650) -> %s", (tap_conn or "").strip())

    return True, None
