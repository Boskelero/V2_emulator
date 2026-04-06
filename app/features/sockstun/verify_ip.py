import ipaddress
import json
import time
from typing import Optional, List

from app.adb.client import ADBClient


def _parse_ip(text: str) -> Optional[str]:
    text = (text or "").strip()
    if not text:
        return None
    # ipify may return raw IP or JSON; handle both.
    if text.startswith("{"):
        try:
            data = json.loads(text)
            text = data.get("ip", "")
        except Exception:
            return None
    try:
        ipaddress.ip_address(text)
        return text
    except Exception:
        return None


def _device_ip(adb: ADBClient, serial: Optional[str], commands: list[str]) -> tuple[Optional[str], List[str]]:
    errors: List[str] = []
    for cmd in commands:
        try:
            out = adb.shell(cmd, device=serial)
        except Exception as exc:
            errors.append(f"{cmd} -> exception: {exc}")
            continue
        text = (out or "").strip()
        if not text:
            errors.append(f"{cmd} -> empty output")
            continue
        ip = _parse_ip(text)
        if ip:
            return ip, errors
        errors.append(f"{cmd} -> unexpected output: {text[:120]}")
    return None, errors


def verify_ip(
    *,
    adb: Optional[ADBClient] = None,
    serial: Optional[str] = None,
    timeout: int = 10,
    attempts: int = 3,
    wait_seconds: float = 1.0,
    print_result: bool = True,
) -> Optional[str]:
    """
    Fetch current public IP from inside the device/emulator (no host fallback).
    Retries up to `attempts` times; on failure prints an error and returns None.
    """
    if not adb:
        if print_result:
            print("ERROR: No ADB client provided for IP check (device-only).")
        return None

    commands = [
        "curl -m 6 -s https://api.ipify.org",
        "wget -T 6 -q -O - https://api.ipify.org",
        "busybox wget -T 6 -q -O - https://api.ipify.org",
        "toybox wget -T 6 -q -O - https://api.ipify.org",
    ]

    ip = None
    last_errors: List[str] = []
    for i in range(max(1, attempts)):
        ip, last_errors = _device_ip(adb, serial, commands)
        if ip:
            break
        time.sleep(wait_seconds)

    if print_result:
        if ip:
            print(f"Current IP (device via api.ipify.org): {ip}")
        else:
            print("ERROR: Could not determine device IP after retries (no host fallback).")
            if last_errors:
                print("Tried device commands:")
                for err in last_errors:
                    print(f" - {err}")
                missing_all = all("not found" in e or "No such file" in e for e in last_errors)
                if missing_all:
                    print("Hint: install curl/wget/busybox in the emulator to enable IP verification.")

    return ip


if __name__ == "__main__":
    verify_ip()
