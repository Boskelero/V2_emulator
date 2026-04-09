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

    time.sleep(1.5)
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
