from __future__ import annotations

import random
import re
import time
import xml.etree.ElementTree as ET
from subprocess import TimeoutExpired

from app.features.browser.config import BrowserConfig, load_browser_config


def browser_close_tabs(*, adb, serial: str | None, logger=None, config: BrowserConfig | None = None) -> bool:
    """
    Close all Chrome tabs using UI-state-aware steps.
    """
    cfg = config or load_browser_config()
    if not adb or not serial:
        print("No ADB device available; cannot close browser tabs.")
        return False

    print(f"Starting Chrome tab cleanup on serial '{serial}'...")
    if logger:
        logger.info("Browser tab cleanup start serial=%s", serial)

    if not _launch_chrome(adb, serial, cfg, logger):
        return False

    if not _open_google_home_before_tab_cleanup(adb, serial, cfg, logger):
        print("Google home pre-step failed or unconfirmed; continuing with tab cleanup...")
        if logger:
            logger.warning("Google home pre-step failed/unconfirmed before tab cleanup; proceeding anyway")

    if not _ensure_tab_switcher(adb, serial, cfg, logger):
        print("Could not open tab switcher; aborting tab cleanup.")
        return False

    tabs = _list_tabs(adb, serial, logger)
    print(f"Detected {len(tabs)} tab(s).")
    if not tabs:
        print("No tabs open; nothing to close.")
        return True

    if _close_all_tabs_button(adb, serial, logger):
        if _confirm_no_tabs(adb, serial, logger):
            print("All tabs closed via Close All.")
            return _open_fresh_tab(adb, serial, cfg, logger)

    if _close_tabs_individually(adb, serial, logger, limit=20):
        if _confirm_no_tabs(adb, serial, logger):
            print("All tabs closed individually.")
            return _open_fresh_tab(adb, serial, cfg, logger)

    print("Failed to confirm all tabs are closed.")
    if logger:
        logger.warning("Tab cleanup failed to confirm zero tabs")
    return False


# Helpers -----------------------------------------------------------------
def _launch_chrome(adb, serial: str, cfg: BrowserConfig, logger) -> bool:
    try:
        print("Ensuring Chrome is in foreground...")
        result = adb.shell(
            f"am start -n {cfg.browser_package}/{cfg.launch_activity}",
            device=serial,
            timeout=8.0,
            return_proc=True,
        )
        if logger:
            logger.info(
                "Chrome launch for tab cleanup rc=%s stdout=%s stderr=%s",
                result.returncode,
                result.stdout.strip(),
                result.stderr.strip(),
            )
        time.sleep(min(cfg.launch_wait_seconds, 3.0))
        return True
    except TimeoutExpired as exc:
        print(f"Chrome launch timed out after {exc.timeout}s: {exc.cmd}")
        if logger:
            logger.error("Chrome launch timeout during tab cleanup: %s", exc)
        return False
    except Exception as exc:
        print(f"Failed to launch Chrome: {exc}")
        if logger:
            logger.error("Chrome launch failed during tab cleanup: %s", exc)
        return False


def _open_google_home_before_tab_cleanup(adb, serial: str, cfg: BrowserConfig, logger) -> bool:
    print("Opening google.com before tab cleanup...")
    intent_cmd = (
        f'am start -a android.intent.action.VIEW -d https://google.com '
        f'{cfg.browser_package}/{cfg.launch_activity}'
    )
    try:
        result = adb.shell(intent_cmd, device=serial, timeout=6.0, return_proc=True)
        if logger:
            logger.info(
                "google.com pre-cleanup intent rc=%s stdout=%s stderr=%s",
                result.returncode,
                result.stdout.strip(),
                result.stderr.strip(),
            )
        if result.returncode != 0:
            print(f"google.com pre-cleanup intent failed rc={result.returncode}")
            return False
    except Exception as exc:
        print(f"google.com pre-cleanup intent failed: {exc}")
        if logger:
            logger.error("google.com pre-cleanup intent failed: %s", exc)
        return False

    settle_seconds = random.uniform(2.5, 4.0)
    print(f"Waiting {settle_seconds:.1f}s on google.com before cleanup...")
    time.sleep(settle_seconds)

    # Optional lightweight confirmation; non-fatal.
    xml = _dump_ui(adb, serial, logger)
    lower = xml.lower()
    google_like = any(
        marker in lower
        for marker in (
            "google.com",
            "google search",
            "before you continue to google",
            "search or type web address",
        )
    )
    if google_like:
        print("google/home-like state detected before tab cleanup.")
        if logger:
            logger.info("google/home-like state detected before tab cleanup")
    else:
        print("google/home-like state not clearly detected; continuing anyway.")
        if logger:
            logger.info("google/home-like state not clearly detected before tab cleanup")
    return True


def _ensure_tab_switcher(adb, serial: str, cfg: BrowserConfig, logger) -> bool:
    state, _, reason = _detect_screen(adb, serial, logger)
    print(f"Screen state before opening switcher: {state} ({reason})")
    if state == "tab_switcher":
        print("Already in tab switcher.")
        return True

    # From normal browser, tap confirmed tab-counter coordinate
    if state == "normal_browser":
        x, y = cfg.tab_switcher_tap
        print(f"Tapping tab counter to open switcher at {x},{y}")
        _tap(adb, serial, x, y, logger, label="Tab switcher button")
        time.sleep(1.0)
        state, _, reason = _detect_screen(adb, serial, logger)
        print(f"Screen state after tab-counter tap: {state} ({reason})")
        if state == "tab_switcher":
            print("Tab switcher opened.")
            return True
        print("Tab switcher did not open after tap.")
        return False

    # unknown: attempt once and re-check
    x, y = cfg.tab_switcher_tap
    print(f"Screen unknown; tapping tab counter {x},{y} to try opening switcher.")
    _tap(adb, serial, x, y, logger, label="Tab switcher button (unknown state)")
    time.sleep(1.0)
    state, _, reason = _detect_screen(adb, serial, logger)
    print(f"Screen state after unknown tap: {state} ({reason})")
    if state == "tab_switcher":
        print("Tab switcher opened from unknown state.")
        return True
    print("Failed to open tab switcher from unknown state.")
    return False


def _detect_screen(adb, serial: str, logger):
    xml = _dump_ui(adb, serial, logger)
    lower = xml.lower()

    card_count = _tab_cards_count(xml)
    close_buttons = _close_buttons(xml)
    omnibox = _omnibox_present(xml)

    tab_switcher_markers = ["search tabs", "tab_grid_card", "tab_switcher_card", "close all tabs"]
    normal_markers = ["search or type web address", "chrome://", "google search"]

    # Strong tab-switcher evidence: cards + close buttons, or multiple cards
    if (card_count >= 1 and len(close_buttons) >= 1) or card_count >= 2:
        reason = f"tab cards={card_count} close_buttons={len(close_buttons)}"
        if logger:
            logger.debug("State=tab_switcher (%s)", reason)
        return "tab_switcher", xml, reason

    if _has_any(lower, tab_switcher_markers) and (card_count >= 1 or len(close_buttons) >= 1):
        reason = f"markers+cards:{card_count} close_buttons:{len(close_buttons)}"
        if logger:
            logger.debug("State=tab_switcher (%s)", reason)
        return "tab_switcher", xml, reason

    if omnibox and card_count == 0:
        reason = "omnibox present, no tab cards"
        if logger:
            logger.debug("State=normal_browser (%s)", reason)
        return "normal_browser", xml, reason

    if _has_any(lower, normal_markers):
        reason = "normal markers present"
        if logger:
            logger.debug("State=normal_browser (%s)", reason)
        return "normal_browser", xml, reason

    reason = "no strong markers"
    if logger:
        logger.debug("State=unknown (%s)", reason)
    return "unknown", xml, reason


def _close_all_tabs_button(adb, serial: str, logger) -> bool:
    xml = _dump_ui(adb, serial, logger)
    bounds = _find_bounds(xml, ["close all tabs", "close all"])
    if bounds:
        x, y = bounds
        print(f"Found 'Close all tabs'; tapping at {x},{y}")
        _tap(adb, serial, x, y, logger, label="Close all tabs")
        time.sleep(1.0)
        return True
    return False


def _close_tabs_individually(adb, serial: str, logger, limit: int = 15) -> bool:
    print("Closing tabs individually...")
    for i in range(1, limit + 1):
        xml = _dump_ui(adb, serial, logger)
        close_bounds = _first_close_button(xml)
        if close_bounds is None:
            if _tab_cards_count(xml) == 0:
                return True
            # fallback single known close-X for first visible card
            close_bounds = (454, 323)
            print(f"No close button found in XML; using fallback close tap at {close_bounds[0]},{close_bounds[1]}")
        x, y = close_bounds
        print(f"Tapping close on tab {i} at {x},{y}")
        _tap(adb, serial, x, y, logger, label=f"Close tab {i}")
        time.sleep(0.7)
        remaining = _tab_cards_count(_dump_ui(adb, serial, logger))
        print(f"Tabs remaining: {remaining}")
        if remaining == 0:
            return True
    print("Reached close-tab attempt limit without confirming zero tabs.")
    return False


def _confirm_no_tabs(adb, serial: str, logger) -> bool:
    time.sleep(0.6)
    return _tab_cards_count(_dump_ui(adb, serial, logger)) == 0


def _open_fresh_tab(adb, serial: str, cfg: BrowserConfig, logger) -> bool:
    print("Opening a fresh tab...")
    x, y = cfg.new_tab_tap
    _tap(adb, serial, x, y, logger, label="New tab button")
    time.sleep(1.0)
    state, _, reason = _detect_screen(adb, serial, logger)
    if state == "normal_browser":
        print("Fresh tab confirmed (normal browser UI).")
        if logger:
            logger.info("Fresh tab opened, state=normal_browser (%s)", reason)
        return True
    if state == "tab_switcher":
        # re-check if at least one card now exists
        tabs = _list_tabs(adb, serial, logger)
        if len(tabs) >= 1:
            print("Fresh tab appears in tab switcher.")
            if logger:
                logger.info("Fresh tab opened; cards now=%s", len(tabs))
            return True
    print(f"Fresh tab not fully confirmed; state={state} ({reason})")
    if logger:
        logger.warning("Fresh tab not confirmed; state=%s reason=%s", state, reason)
    return False


def _list_tabs(adb, serial: str, logger):
    xml = _dump_ui(adb, serial, logger)
    return _tab_cards(xml)


def _tab_cards(xml: str):
    try:
        tree = ET.fromstring(xml)
    except Exception:
        return []

    cards = []
    for node in tree.iter():
        rid = node.attrib.get("resource-id", "").lower()
        if any(key in rid for key in ("tab_grid_card", "tab_switcher_card", "tab_thumbnail", "tab_list_item")):
            center = _bounds_to_center(node.attrib.get("bounds", ""))
            if center:
                cards.append(center)
    return cards


def _tab_cards_count(xml: str) -> int:
    return len(_tab_cards(xml))


def _close_buttons(xml: str):
    try:
        tree = ET.fromstring(xml)
    except Exception:
        return []

    centers = []
    for node in tree.iter():
        rid = node.attrib.get("resource-id", "").lower()
        text = (node.attrib.get("text", "") + " " + node.attrib.get("content-desc", "")).lower()
        if any(key in rid for key in ("close_button", "tab_close", "action_dismiss", "remove")) or "close" in text:
            center = _bounds_to_center(node.attrib.get("bounds", ""))
            if center:
                centers.append(center)
    return centers


def _first_close_button(xml: str):
    try:
        tree = ET.fromstring(xml)
    except Exception:
        return None

    for node in tree.iter():
        rid = node.attrib.get("resource-id", "").lower()
        text = (node.attrib.get("text", "") + " " + node.attrib.get("content-desc", "")).lower()
        if any(key in rid for key in ("close_button", "tab_close", "action_dismiss", "remove")) or "close" in text:
            center = _bounds_to_center(node.attrib.get("bounds", ""))
            if center:
                return center
    return None


def _omnibox_present(xml: str) -> bool:
    try:
        tree = ET.fromstring(xml)
    except Exception:
        return False
    for node in tree.iter():
        rid = node.attrib.get("resource-id", "").lower()
        desc = node.attrib.get("content-desc", "").lower()
        if "url_bar" in rid or "omnibox" in rid or "address and search bar" in desc:
            return True
    return False


def _has_any(text: str, needles: list[str]) -> bool:
    return any(n in text for n in needles)


def _find_bounds(xml: str, needles: list[str], prefer_ids: list[str] | None = None):
    """
    Return center (x, y) of first matching node whose attributes contain any needle.
    prefer_ids lets us match resource-id substrings with higher priority.
    """
    try:
        tree = ET.fromstring(xml)
    except Exception:
        return None

    nodes = list(tree.iter())

    if prefer_ids:
        for node in nodes:
            rid = node.attrib.get("resource-id", "").lower()
            if any(pid in rid for pid in prefer_ids):
                b = node.attrib.get("bounds", "")
                center = _bounds_to_center(b)
                if center:
                    return center

    for node in nodes:
        attrs = " ".join(
            [
                node.attrib.get("text", ""),
                node.attrib.get("content-desc", ""),
                node.attrib.get("resource-id", ""),
            ]
        ).lower()
        if any(n in attrs for n in needles):
            b = node.attrib.get("bounds", "")
            center = _bounds_to_center(b)
            if center:
                return center
    return None


def _bounds_to_center(bounds: str):
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds or "")
    if not m:
        return None
    x1, y1, x2, y2 = map(int, m.groups())
    return (x1 + x2) // 2, (y1 + y2) // 2


def _tap(adb, serial: str, x: int, y: int, logger, label: str = "tap"):
    try:
        result = adb.shell(f"input tap {x} {y}", device=serial, timeout=5.0, return_proc=True)
        if logger:
            logger.info("%s at %s,%s rc=%s stdout=%s stderr=%s", label, x, y, result.returncode, result.stdout.strip(), result.stderr.strip())
    except Exception as exc:
        print(f"{label} failed at {x},{y}: {exc}")
        if logger:
            logger.error("%s failed at %s,%s: %s", label, x, y, exc)


def _dump_ui(adb, serial: str, logger) -> str:
    try:
        adb.shell("uiautomator dump /sdcard/browser_tabs.xml", device=serial, timeout=6.0)
        xml = adb.shell("cat /sdcard/browser_tabs.xml", device=serial, timeout=4.0) or ""
        return xml
    except TimeoutExpired as exc:
        print(f"UI dump timed out after {exc.timeout}s")
        if logger:
            logger.debug("UI dump timeout: %s", exc)
        return ""
    except Exception as exc:
        if logger:
            logger.debug("UI dump failed: %s", exc)
        return ""
