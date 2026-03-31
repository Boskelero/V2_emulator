from __future__ import annotations

import subprocess
import time
from pathlib import Path
from urllib.request import urlopen
import xml.etree.ElementTree as ET

from app.adb.client import ADBClient


# Reference layout is 1080x1920 (LDPlayer default). We scale taps to current size.
REF_W, REF_H = 1080, 1920
VPN_TOGGLE = (360, 1290)        # drawer entry "VPN Off/On"
VPN_OK = (873, 1250)            # Android VPN dialog OK button (approx)
DRAWER_SWIPE = (5, 200, 900, 200, 300)  # left-to-right swipe


def _dump_ui(serial: str, adb: ADBClient, logger, timeout: int = 12) -> str | None:
    try:
        adb.shell("uiautomator dump /sdcard/window_dump.xml", device=serial)
        raw = adb.shell("cat /sdcard/window_dump.xml", device=serial)
        if not raw:
            return None
        # Some devices prepend a log line; keep only from XML prolog onward.
        idx = raw.find("<?xml")
        if idx >= 0:
            return raw[idx:]
    except Exception as exc:
        logger.warning("[postern] UI dump failed: %s", exc)
    return None


def _bounds_center(bounds: str) -> tuple[int, int] | None:
    if bounds.startswith("[") and "][" in bounds:
        try:
            left, top = bounds[1:].split("]")[0].split(",")
            right, bottom = bounds.split("[")[2].rstrip("]").split(",")
            cx = (int(left) + int(right)) // 2
            cy = (int(top) + int(bottom)) // 2
            return cx, cy
        except Exception:
            return None
    return None


def _find_text_center(xml: str, text: str) -> tuple[int, int] | None:
    try:
        root = ET.fromstring(xml)
    except Exception:
        return None
    for node in root.iter("node"):
        if node.get("text") != text:
            continue
        center = _bounds_center(node.get("bounds", ""))
        if center:
            return center
    return None


def _find_contentdesc_center(xml: str, substr: str) -> tuple[int, int] | None:
    try:
        root = ET.fromstring(xml)
    except Exception:
        return None
    for node in root.iter("node"):
        cd = node.get("content-desc", "")
        if substr in cd:
            center = _bounds_center(node.get("bounds", ""))
            if center:
                return center
    return None


def _find_vpn_dialog_ok(xml: str) -> tuple[int, int] | None:
    try:
        root = ET.fromstring(xml)
    except Exception:
        return None
    ok_texts = {"OK", "Allow", "Yes", "Continue", "Start now"}
    ok_ids = {
        "android:id/button1",
        "com.android.vpndialogs:id/button1",
        "com.android.settings:id/button1",
    }
    for node in root.iter("node"):
        if node.get("text") in ok_texts or node.get("resource-id") in ok_ids:
            center = _bounds_center(node.get("bounds", ""))
            if center:
                return center
    return None


def _screen_size(adb: ADBClient, serial: str, logger) -> tuple[int | None, int | None]:
    try:
        out = adb.shell("wm size", device=serial) or ""
        if ":" in out and "x" in out:
            part = out.split(":")[1].strip()
            w, h = part.split("x")
            return int(w), int(h)
    except Exception as exc:
        logger.warning("[postern] Failed to read screen size: %s", exc)
    return None, None


def _scale(serial: str, adb: ADBClient, logger):
    w, h = _screen_size(adb, serial, logger)
    sx = w / REF_W if w else 1.0
    sy = h / REF_H if h else 1.0
    return sx, sy


def _tap(x: float, y: float, serial: str, adb: ADBClient, logger, label: str):
    xi, yi = int(x), int(y)
    logger.info("[postern] tap %-18s (%s,%s)", label, xi, yi)
    adb.shell(f"input tap {xi} {yi}", device=serial)


def _drawer_open(serial: str, adb: ADBClient, logger) -> tuple[bool, tuple[int, int] | None, str | None]:
    xml = _dump_ui(serial, adb, logger)
    if not xml:
        return False, None, None
    # drawer presence check
    if "left_drawer" not in xml and "VPN Off" not in xml and "VPN On" not in xml:
        return False, None, None
    center_off = _find_text_center(xml, "VPN Off")
    center_on = _find_text_center(xml, "VPN On")
    if center_off:
        return True, center_off, "off"
    if center_on:
        return True, center_on, "on"
    return False, None, None


def _open_drawer(serial: str, adb: ADBClient, logger, sx: float, sy: float):
    # Try content-desc first
    xml = _dump_ui(serial, adb, logger)
    cd_center = _find_contentdesc_center(xml or "", "navigation drawer")
    if cd_center:
        _tap(cd_center[0], cd_center[1], serial, adb, logger, "nav_icon")
        time.sleep(0.8)
        opened, center, state = _drawer_open(serial, adb, logger)
        if opened:
            return center, state

    # Try hamburger tap then multiple swipe heights
    y_candidates = [120, 320, 640, 960, 1280]
    for idx, y_rel in enumerate(y_candidates):
        if idx == 0:
            _tap(60 * sx, 120 * sy, serial, adb, logger, "hamburger")
        else:
            y = int(y_rel * sy)
            x1, y1, x2, y2, dur = DRAWER_SWIPE
            logger.info("[postern] open drawer swipe attempt %s y=%s", idx, y)
            adb.shell(f"input swipe {x1} {y} {x2} {y} {dur}", device=serial)
        time.sleep(0.8)
        opened, center, state = _drawer_open(serial, adb, logger)
        if opened:
            return center, state
    return None, None


def _ensure_postern_home(serial: str, adb: ADBClient, logger):
    """
    Try to exit any sub-screen (rule editor/proxy editor) back to the main
    list where the nav drawer is present.
    """
    for i in range(3):
        adb.shell("input keyevent 4", device=serial)  # BACK
        time.sleep(0.5)
        xml = _dump_ui(serial, adb, logger)
        if xml and ("Add Rule" in xml or "Proxy" in xml or "Rules" in xml):
            return
    # Also tap toolbar up (top-left) once
    _tap(40, 140, serial, adb, logger, "toolbar_up")
    time.sleep(0.5)


def _handle_vpn_prompt(serial: str, adb: ADBClient, logger, sx: float, sy: float):
    _tap(VPN_OK[0] * sx, VPN_OK[1] * sy, serial, adb, logger, "vpn_ok")
    # extra keyevents in case the dialog is focusable
    for key in (66, 23):  # ENTER, DPAD_CENTER
        adb.shell(f"input keyevent {key}", device=serial)
        time.sleep(0.2)


def _poke_vpn_prompt_if_present(serial: str, adb: ADBClient, logger):
    xml = _dump_ui(serial, adb, logger)
    if not xml:
        return False
    center = _find_vpn_dialog_ok(xml)
    if center:
        _tap(center[0], center[1], serial, adb, logger, "vpn_dialog_ok")
        time.sleep(0.6)
        return True
    return False


def _wait_for_tun(serial: str, adb: ADBClient, logger, timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        _poke_vpn_prompt_if_present(serial, adb, logger)
        out = adb.shell("ip addr | grep -E '^\\d+: tun'", device=serial).strip()
        if out:
            logger.info("[postern] tun detected: %s", out.splitlines()[0])
            return True
        time.sleep(0.6)
    logger.warning("[postern] tun interface not detected within %.1fs", timeout)
    return False


def _get_host_ip(logger) -> str | None:
    for endpoint in ("https://api.ipify.org", "https://api64.ipify.org", "http://ifconfig.me/ip"):
        try:
            with urlopen(endpoint, timeout=8) as resp:
                val = resp.read().decode().strip()
                if val:
                    return val
        except Exception:
            continue
    logger.warning("[postern] host IP lookup failed")
    return None


def _get_emulator_ip(serial: str, adb: ADBClient, logger) -> str | None:
    cmds = [
        "curl -L --silent --max-time 8 https://api.ipify.org",
        "wget -qO- https://api.ipify.org",
        "toybox wget -qO- https://api.ipify.org",
    ]
    for cmd in cmds:
        out = adb.shell(cmd, device=serial).strip()
        if out and len(out) >= 7:
            return out
    logger.warning("[postern] emulator IP lookup failed (curl/wget not available?)")
    return None


def _capture_debug(serial: str, adb: ADBClient, logger, label: str):
    """Best-effort screenshot + UI dump to logs/ for post-mortem."""
    logs_dir = Path("logs")
    logs_dir.mkdir(exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    remote_png = f"/sdcard/postern_{label}_{ts}.png"
    local_png = logs_dir / f"postern_{label}_{ts}.png"
    local_xml = logs_dir / f"postern_{label}_{ts}.xml"
    try:
        adb.shell(f"screencap -p {remote_png}", device=serial)
        # pull via subprocess to avoid extending ADBClient
        subprocess.run([str(adb.adb_path), "-s", serial, "pull", remote_png, str(local_png)], capture_output=True)
        xml = adb.shell("uiautomator dump /sdcard/window_dump.xml && cat /sdcard/window_dump.xml", device=serial)
        local_xml.write_text(xml, encoding="utf-8")
        logger.info("[postern] saved debug snapshot %s", local_png)
    except Exception as exc:
        logger.warning("[postern] snapshot failed: %s", exc)


def activate_postern(serial: str, adb: ADBClient, logger) -> bool:
    """Toggle Postern VPN and verify tunneling + IP change."""
    sx, sy = _scale(serial, adb, logger)

    logger.info("[postern] pregrant ACTIVATE_VPN (best-effort)")
    try:
        adb.shell("appops set com.tunnelworkshop.postern ACTIVATE_VPN allow", device=serial)
    except Exception:
        pass

    _ensure_postern_home(serial, adb, logger)

    toggle_center, state = _open_drawer(serial, adb, logger, sx, sy)
    if not toggle_center:
        logger.error("[postern] could not find VPN toggle in drawer")
        _capture_debug(serial, adb, logger, "drawer_not_found")
        return False

    if state == "on":
        logger.info("[postern] VPN already ON in drawer; skipping toggle")
    else:
        _tap(toggle_center[0], toggle_center[1], serial, adb, logger, "vpn_toggle_found")
        time.sleep(0.8)
        _handle_vpn_prompt(serial, adb, logger, sx, sy)
        time.sleep(1.2)
        _handle_vpn_prompt(serial, adb, logger, sx, sy)
        _poke_vpn_prompt_if_present(serial, adb, logger)

    if not _wait_for_tun(serial, adb, logger):
        _capture_debug(serial, adb, logger, "tun_timeout")
        return False

    host_ip = _get_host_ip(logger)
    emu_ip = _get_emulator_ip(serial, adb, logger)
    if host_ip and emu_ip:
        if host_ip == emu_ip:
            logger.error("[postern] IP unchanged (host=%s emulator=%s)", host_ip, emu_ip)
            _capture_debug(serial, adb, logger, "ip_same")
            return False
        logger.info("[postern] IP changed host=%s emulator=%s", host_ip, emu_ip)
    else:
        logger.warning("[postern] IP check skipped (missing host or emulator IP)")

    return True
