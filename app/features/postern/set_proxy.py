from __future__ import annotations

from pathlib import Path
import time
from app.adb.client import ADBClient


PROXY_LIST_PATH = Path("app/features/proxy/proxy-list.txt.txt")


def _load_first_proxy() -> str | None:
    if not PROXY_LIST_PATH.exists():
        return None
    for line in PROXY_LIST_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            return line
    return None


def set_proxy(serial: str, adb: ADBClient, logger=None) -> None:
    """Stub: grab first proxy from list and store it for later use."""
    if not serial:
        raise ValueError("ADB serial is required for rules tap")

    temp_proxy = _load_first_proxy()
    if not temp_proxy:
        print(f"ERROR: No proxy found in {PROXY_LIST_PATH}")
        return

    print(f"Will set Proxy: {temp_proxy}")
    time.sleep(0.8)

    # Postern Updates / click ok
    out = adb.shell("input tap 868 1186", device=serial)
    time.sleep(0.8)


    # Postern connection request vpn / click ok
    out = adb.shell("input tap 872 1335", device=serial)
    time.sleep(0.8)


    # Edit proxy1
    out = adb.shell("input tap 300 270", device=serial)
    time.sleep(0.8)



    if logger:
        logger.info("Postern Updates - click ok tap at (868,1186) -> %s", (out or "").strip())
        logger.info("Postern connection request vpn (872,1335) -> %s", (out or "").strip())
        logger.info("Edit proxy1 (300,270) -> %s", (out or "").strip())
        logger.info("Selected proxy: %s", temp_proxy)

    print("done")
