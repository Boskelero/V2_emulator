from __future__ import annotations
import time

from app.adb.client import ADBClient


def run(serial: str, adb: ADBClient, logger) -> None:
    """Run manual rule tap sequence starting from Proxies screen.

    Performs taps to open the sidebar and then Rules.
    """
    print("Starting with Postern Rules..")
    if not serial:
        raise ValueError("ADB serial is required for rules tap")

    # Scale taps from 1080x1920 reference to current screen size
    ref_w, ref_h = 1080, 1920
    cur_w, cur_h = _screen_size(adb, serial, logger)
    sx = cur_w / ref_w if cur_w else 1.0
    sy = cur_h / ref_h if cur_h else 1.0
    logger.info("Rules tap scaling: ref=(%s,%s) actual=(%s,%s) scale=(%.3f,%.3f)", ref_w, ref_h, cur_w, cur_h, sx, sy)

    steps = [
        ("Sidebar tap", (33, 150)),
        ("Rules tap", (150, 576)),
        ("Edit Rule2", (150, 400)),
        ("Display list", (95, 520)),
        ("Select Proxy/Tunnel", (155, 800)),
        ("Save", (550, 1050)),
        ("Sidebar tap", (33, 150)),
    ]
    for label, (x, y) in steps:
        xs = int(x * sx)
        ys = int(y * sy)
        cmd = f"input tap {xs} {ys}"
        out = adb.shell(cmd, device=serial)
        logger.info("%s at (%s,%s) scaled->(%s,%s) -> %s", label, x, y, xs, ys, (out or "").strip())
        time.sleep(1.0)

    print("Postern rule has been activated")
    logger.info("Postern rule tap sequence completed.")


def _screen_size(adb: ADBClient, serial: str, logger) -> tuple[int | None, int | None]:
    try:
        out = adb.shell("wm size", device=serial) or ""
        # Expected: Physical size: 720x1280
        if ":" in out and "x" in out:
            part = out.split(":")[1].strip()
            w, h = part.split("x")
            return int(w), int(h)
    except Exception as exc:
        logger.warning("Failed to read screen size: %s", exc)
    return None, None
