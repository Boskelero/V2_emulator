from __future__ import annotations

from pathlib import Path
import time
from app.adb.client import ADBClient


PROXY_LIST_PATH = Path("app/features/proxy/proxy-list.txt")


def _load_first_proxy() -> str | None:
    if not PROXY_LIST_PATH.exists():
        return None
    for line in PROXY_LIST_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            return line
    return None


def set_proxy(serial: str, adb: ADBClient, logger=None) -> None:
    """Grab first proxy from list, fill Postern proxy form, save."""
    if not serial:
        raise ValueError("ADB serial is required for rules tap")

    proxy_line = _load_first_proxy()
    if not proxy_line:
        print(f"ERROR: No proxy found in {PROXY_LIST_PATH}")
        return False
    parts = proxy_line.split(":")
    host = parts[0] if len(parts) > 0 else ""
    port = parts[1] if len(parts) > 1 else ""
    user = parts[2] if len(parts) > 2 else ""
    pwd = parts[3] if len(parts) > 3 else ""

    print(f"Will set Proxy: {proxy_line}")
    time.sleep(0.8)

    # Postern Updates / click ok
    out = adb.shell("input tap 868 1186", device=serial)
    time.sleep(1.5)


    # Postern connection request vpn / click ok
    out = adb.shell("input tap 872 1335", device=serial)
    time.sleep(1.5)


    # Edit proxy1
    out = adb.shell("input tap 300 270", device=serial)
    time.sleep(0.8)


    # Set name
    # 1. Tap to focus the field
    adb.shell("input tap 130 365", device=serial)
    time.sleep(0.8)  # Wait for focus

    # 2. Move caret to end and clear via repeated backspace (reliable vs Ctrl+A)
    adb.shell("input keyevent 123", device=serial)  # KEYCODE_MOVE_END
    for _ in range(40):
        adb.shell("input keyevent 67", device=serial)  # KEYCODE_DEL
    time.sleep(0.2)

    # 3. Now type the new name
    name = "iproyal"
    adb.shell(f"input text {name}", device=serial)






    time.sleep(0.8)
    # Set Server address
    adb.shell("input tap 110 550", device=serial)
    time.sleep(0.5)  # Wait for focus
    adb.shell("input keyevent 123", device=serial)  # move end
    for _ in range(40):
        adb.shell("input keyevent 67", device=serial)  # backspace
    time.sleep(0.2)
    server_address = host
    if server_address:
        adb.shell(f"input text {server_address}", device=serial)


    # Set Port
    time.sleep(0.8)
    adb.shell("input tap 135 698", device=serial)
    time.sleep(0.5)  # Wait for focus
    adb.shell("input keyevent 123", device=serial)  # move end
    for _ in range(40):
        adb.shell("input keyevent 67", device=serial)  # backspace
    time.sleep(0.2)
    set_port = port
    if set_port:
        adb.shell(f"input text {set_port}", device=serial)


    # Set server typ
    time.sleep(0.8)
    adb.shell("input tap 190 877", device=serial)

    # Select Socks5
    time.sleep(0.5)
    adb.shell("input tap 130 1300", device=serial)
    time.sleep(0.5)

    # Set username
    time.sleep(0.5)
    adb.shell("input tap 209 1040", device=serial)
    time.sleep(0.5)
    if user:
        adb.shell("input keyevent 123", device=serial)
        for _ in range(40):
            adb.shell("input keyevent 67", device=serial)
        time.sleep(0.2)
        adb.shell(f"input text {user}", device=serial)

    # Set password
    time.sleep(0.5)
    adb.shell("input tap 196 1207", device=serial)
    time.sleep(0.5)
    if pwd:
        adb.shell("input keyevent 123", device=serial)
        for _ in range(40):
            adb.shell("input keyevent 67", device=serial)
        time.sleep(0.2)
        adb.shell(f"input text {pwd}", device=serial)

    # Save
    time.sleep(0.5)
    adb.shell("input tap 500 1626", device=serial)
    time.sleep(2.0)

    # quick sanity: stay on form a moment to let save finish
    time.sleep(0.8)




    if logger:
        logger.info("Postern Updates - click ok tap at (868,1186) -> %s", (out or "").strip())
        logger.info("Postern connection request vpn (872,1335) -> %s", (out or "").strip())
        logger.info("Edit proxy1 (300,270) -> %s", (out or "").strip())
        logger.info("Set name (130,365) -> %s", (out or "").strip())
        logger.info("Set server address (130,365) -> %s", (out or "").strip())
        logger.info("Set port (135,698) -> %s", (out or "").strip())
        logger.info("Set server type (130,1300) -> %s", (out or "").strip())
        logger.info("Set username (209,1040)")
        logger.info("Set password (196,1207)")
        logger.info("Save tap (500,1626)")
        logger.info("Selected proxy: %s", proxy_line)

    print("done")
    return True
