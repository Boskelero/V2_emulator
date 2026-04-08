from __future__ import annotations

import time
from app.adb.client import ADBClient

from app.features.sockstun.config import SockstunConfig, load_sockstun_config
from app.features.fivesim.storage import (
    load_current_account_record,
    update_current_account,
    update_account_record,
    CURRENT_POINTER,
)


def _load_first_proxy(path) -> str | None:
    if not path.exists():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            return line
    return None


def set_proxy(serial: str, adb: ADBClient, config: SockstunConfig | None = None, logger=None) -> tuple[bool, str | None]:
    """Grab first proxy from list, fill SocksTun proxy form, save."""
    if not serial:
        raise ValueError("ADB serial is required for rules tap")

    cfg = config or load_sockstun_config()
    proxy_line = _load_first_proxy(cfg.proxy_list_path)
    if not proxy_line:
        print(f"ERROR: No proxy found in {cfg.proxy_list_path}")
        return False, None
    parts = proxy_line.split(":")
    host = parts[0] if len(parts) > 0 else ""
    port = parts[1] if len(parts) > 1 else ""
    user = parts[2] if len(parts) > 2 else ""
    pwd = parts[3] if len(parts) > 3 else ""

    print(f"Setting SocksTun proxy to {proxy_line} ...")
    time.sleep(0.8)

    # SocksTun Connection Request / click ok
    tap_conn = adb.shell("input tap 877 1338", device=serial)
    time.sleep(2.5)


    # Set socks address
    tap_addr = adb.shell("input tap 500 341", device=serial)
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
    tap_port = adb.shell("input tap 500 513", device=serial)
    time.sleep(0.5)  # Wait for focus
    adb.shell("input keyevent 123", device=serial)  # move end
    for _ in range(40):
        adb.shell("input keyevent 67", device=serial)  # backspace
    time.sleep(0.2)
    set_port = port
    if set_port:
        adb.shell(f"input text {set_port}", device=serial)


    # Set username
    time.sleep(0.5)
    tap_user = adb.shell("input tap 500 685", device=serial)
    time.sleep(0.5)
    if user:
        adb.shell("input keyevent 123", device=serial)
        for _ in range(40):
            adb.shell("input keyevent 67", device=serial)
        time.sleep(0.2)
        adb.shell(f"input text {user}", device=serial)

    # Set password
    time.sleep(0.5)
    tap_pwd = adb.shell("input tap 500 852", device=serial)
    time.sleep(0.5)
    if pwd:
        adb.shell("input keyevent 123", device=serial)
        for _ in range(40):
            adb.shell("input keyevent 67", device=serial)
        time.sleep(0.2)
        adb.shell(f"input text {pwd}", device=serial)



    # Remove IPv6
    time.sleep(0.5)
    tap_ipv6 = adb.shell("input tap 318 1430", device=serial)
    time.sleep(2.0)


    # Set Global
    time.sleep(0.5)
    tap_global = adb.shell("input tap 596 1430", device=serial)
    time.sleep(2.0)


    # Save
    time.sleep(0.5)
    tap_save = adb.shell("input tap 300 1594", device=serial)
    time.sleep(2.0)

    # Enable
    tap_enable = adb.shell("input tap 788 1594", device=serial)
    time.sleep(15.0)

    if logger:
        logger.info("SocksTun Connection Request tap (877,1338) -> %s", (tap_conn or "").strip())
        logger.info("SocksTun address tap (500,341) -> %s", (tap_addr or "").strip())
        logger.info("SocksTun port tap (500,513) -> %s", (tap_port or "").strip())
        logger.info("SocksTun username tap (500,685) -> %s", (tap_user or "").strip())
        logger.info("SocksTun password tap (500,852) -> %s", (tap_pwd or "").strip())
        logger.info("SocksTun IPv6 toggle tap (318,1430) -> %s", (tap_ipv6 or "").strip())
        logger.info("SocksTun Global toggle tap (596,1430) -> %s", (tap_global or "").strip())
        logger.info("SocksTun save tap (300,1594) -> %s", (tap_save or "").strip())
        logger.info("SocksTun enable tap (788,1594) -> %s", (tap_enable or "").strip())
        logger.info("SocksTun Selected proxy: %s", proxy_line)

    print(f"SUCCESS: SocksTun proxy applied -> {host}:{port}")
    return True, proxy_line


def persist_proxy_to_account(proxy_line: str, logger=None):
    """
    Persist a verified proxy to the current account.
    Only call this after IP verification succeeds.
    """
    print(f"[DEBUG] persist_proxy_to_account: proxy_line={proxy_line}")
    print(f"[DEBUG] persist_proxy_to_account: pointer file={CURRENT_POINTER}")
    account = load_current_account_record() or {}
    phone_key = account.get("phone_key")
    if not account or not phone_key:
        print("WARNING: No current account; proxy not persisted.")
        return False

    parts = proxy_line.split(":")
    host = parts[0] if len(parts) > 0 else None
    port = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
    user = parts[2] if len(parts) > 2 else None
    pwd = parts[3] if len(parts) > 3 else None

    updates = {
        "proxy": {
            "raw": proxy_line,
            "host": host,
            "port": port,
            "username": user,
            "password": pwd,
        }
    }

    try:
        print("[DEBUG] persist_proxy_to_account: calling update_current_account")
        update_current_account(updates)
        path_used = "current_account pointer path"
    except Exception as exc:
        print(f"[DEBUG] persist_proxy_to_account: update_current_account failed: {exc}, falling back")
        update_account_record(phone_key, updates)
        path_used = f"active/{phone_key}.json"

    # Read back and print proxy block to confirm
    refreshed = load_current_account_record() or {}
    proxy_after = (refreshed.get("proxy") or {})
    print(f"[DEBUG] persist_proxy_to_account: path_used={path_used}")
    print(f"[DEBUG] persist_proxy_to_account: proxy_after_write={proxy_after}")

    if logger:
        logger.info("Persisted proxy to current account: %s", proxy_line)
    print("Proxy persisted to active account.")
    return True
