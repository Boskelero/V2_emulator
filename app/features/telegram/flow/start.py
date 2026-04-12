from __future__ import annotations

import random
import time
from app.adb.client import ADBClient


def enter_telegram(adb: ADBClient, serial: str | None, logger=None) -> tuple[bool, str | None]:
    """Tap the Start Messaging button on Telegram's first page (simple stub)."""
    if not serial:
        return False, "No ADB serial provided"

    wait_budget = random.uniform(6.0, 10.0)
    print(f"Telegram: settling UI before first tap (~{wait_budget:.1f}s max)...")
    start_visible, waited = _wait_for_telegram_start_screen(
        adb=adb,
        serial=serial,
        logger=logger,
        min_wait_seconds=6.0,
        max_wait_seconds=wait_budget,
    )
    if logger:
        logger.info(
            "Telegram settle completed before Start Messaging tap: waited=%.2fs start_screen_detected=%s",
            waited,
            start_visible,
        )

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


def _wait_for_telegram_start_screen(
    *,
    adb: ADBClient,
    serial: str,
    logger=None,
    min_wait_seconds: float = 6.0,
    max_wait_seconds: float = 10.0,
    poll_seconds: float = 1.0,
) -> tuple[bool, float]:
    """
    Wait for Telegram start screen markers before the first interaction.
    Keeps at least `min_wait_seconds` patience to avoid tapping too early.
    """
    start = time.time()
    deadline = start + max(min_wait_seconds, max_wait_seconds)
    marker_seen = False

    while time.time() < deadline:
        seen = _telegram_start_marker_visible(adb=adb, serial=serial, logger=logger)
        marker_seen = marker_seen or seen
        elapsed = time.time() - start
        if marker_seen and elapsed >= min_wait_seconds:
            break
        remaining = deadline - time.time()
        if remaining <= 0:
            break
        time.sleep(min(poll_seconds, remaining))

    elapsed_total = time.time() - start
    if elapsed_total < min_wait_seconds:
        time.sleep(min_wait_seconds - elapsed_total)
        elapsed_total = time.time() - start

    return marker_seen, elapsed_total


def _telegram_start_marker_visible(*, adb: ADBClient, serial: str, logger=None) -> bool:
    markers = [
        "start messaging",
        "your phone number",
        "enter your phone number",
        "phone number",
        "country",
        "telegram",
    ]
    try:
        adb.shell("uiautomator dump /sdcard/telegram_start_wait.xml", device=serial)
        xml = adb.shell("cat /sdcard/telegram_start_wait.xml", device=serial) or ""
        lower = xml.lower()
        return any(marker in lower for marker in markers)
    except Exception as exc:
        if logger:
            logger.debug("Telegram start marker check failed: %s", exc)
        return False
