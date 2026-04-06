from __future__ import annotations

import re
import time
from typing import Optional, Tuple

from app.adb.client import ADBClient


def ensure_chrome_ready(*, adb: ADBClient, serial: str | None, logger=None) -> bool:
    """
    Handle Chrome first-run onboarding.
    Looks for 'Welcome to Chrome' / 'Use without an account' and dismisses it.
    Returns True when Chrome is ready for navigation.
    """
    if not serial:
        return False

    try:
        adb.shell("uiautomator dump /sdcard/chrome_onboard.xml", device=serial)
        xml = adb.shell("cat /sdcard/chrome_onboard.xml", device=serial) or ""
    except Exception as exc:
        if logger:
            logger.debug("chrome onboarding dump failed: %s", exc)
        return True  # don't block if we cannot detect

    if not _contains_onboarding(xml):
        return True

    # Fixed first-click coordinates for onboarding "Use without an account"
    x, y = 550, 1595
    try:
        adb.shell(f"input tap {x} {y}", device=serial)
        time.sleep(1.5)
        return True
    except Exception as exc:
        if logger:
            logger.debug("chrome onboarding tap failed: %s", exc)
        return False


def _contains_onboarding(xml: str) -> bool:
    markers = ["Welcome to Chrome", "Use without an account", "Add account to device"]
    return any(m.lower() in xml.lower() for m in markers)


def _find_bounds_for_text(xml: str, needle: str) -> Optional[Tuple[int, int, int, int]]:
    pattern = re.compile(
        rf'text="[^"]*{re.escape(needle)}[^"]*".*?bounds="\\[(\\d+),(\\d+)\\]\\[(\\d+),(\\d+)\\]"', re.IGNORECASE
    )
    m = pattern.search(xml)
    if not m:
        return None
    return tuple(int(g) for g in m.groups())


def _center(bounds: Tuple[int, int, int, int]) -> Tuple[int, int]:
    x1, y1, x2, y2 = bounds
    return (x1 + x2) // 2, (y1 + y2) // 2
