from __future__ import annotations

import time
import re
import random
from subprocess import TimeoutExpired
from typing import Optional

from app.features.browser.config import BrowserConfig, load_browser_config
from app.features.browser.actions.data_loader import _get_random_website


def browser_visit(
    url: str | None,
    *,
    adb,
    serial: str | None,
    logger=None,
    config: BrowserConfig | None = None,
) -> bool:
    cfg = config or load_browser_config()
    if not adb or not serial:
        print("No ADB device available; cannot visit website.")
        return False

    target_url = _normalize_url(url) if url else _normalize_url(_get_random_website(logger))

    print(f"Starting website visit: {target_url}")
    if logger:
        logger.info("browser_visit start url=%s", target_url)

    if not _ensure_chrome_foreground(adb, serial, cfg, logger):
        return False

    # Try intent first, fallback to manual entry.
    if _launch_url_intent(adb, serial, cfg, target_url, logger):
        if _confirm_page_loaded(adb, serial, target_url, logger):
            print("Target page confirmed.")
            if logger:
                logger.info("Visit success via intent")
            _simulate_human_browsing(adb, serial, logger)
            return True
        print("Intent navigation not confirmed; trying fallback...")
        if logger:
            logger.info("Intent navigation not confirmed; attempting fallback")

    print("Intent failed or unconfirmed -> fallback...")
    for attempt in range(1, 3):
        if _fallback_open_url(adb, serial, cfg, target_url, logger):
            if _confirm_page_loaded(adb, serial, target_url, logger):
                print("Visit success (fallback confirmed).")
                if logger:
                    logger.info("Visit success via fallback attempt=%s", attempt)
                _simulate_human_browsing(adb, serial, logger)
                return True
        time.sleep(0.8)

    print("Visit failed: page not confirmed.")
    if logger:
        logger.warning("browser_visit failed for url=%s", target_url)
    return False


# Helpers -----------------------------------------------------------------
def _ensure_chrome_foreground(adb, serial: str, cfg: BrowserConfig, logger) -> bool:
    try:
        print("Ensuring Chrome foreground...")
        result = adb.shell(
            f"am start -n {cfg.browser_package}/{cfg.launch_activity}",
            device=serial,
            timeout=8.0,
            return_proc=True,
        )
        if logger:
            logger.info(
                "Chrome foreground rc=%s stdout=%s stderr=%s",
                result.returncode,
                result.stdout.strip(),
                result.stderr.strip(),
            )
        time.sleep(min(cfg.launch_wait_seconds, 3.0))
        return True
    except TimeoutExpired as exc:
        print(f"Chrome launch timed out after {exc.timeout}s: {exc.cmd}")
        if logger:
            logger.error("Chrome launch timeout (visit): %s", exc)
        return False
    except Exception as exc:
        print(f"Failed to launch Chrome: {exc}")
        if logger:
            logger.error("Chrome launch failed (visit): %s", exc)
        return False


def _launch_url_intent(adb, serial: str, cfg: BrowserConfig, url: str, logger) -> bool:
    print("Launching via intent...")
    intent_cmd = (
        f'am start -a android.intent.action.VIEW -d "{url}" '
        f'{cfg.browser_package}/{cfg.launch_activity}'
    )
    try:
        result = adb.shell(intent_cmd, device=serial, timeout=6.0, return_proc=True)
        if logger:
            logger.info(
                "Visit intent rc=%s stdout=%s stderr=%s",
                result.returncode,
                result.stdout.strip(),
                result.stderr.strip(),
            )
        if result.returncode != 0:
            print(f"Intent command failed rc={result.returncode}")
            return False
    except Exception as exc:
        print(f"Intent launch failed: {exc}")
        if logger:
            logger.error("Intent launch failed: %s", exc)
        return False

    time.sleep(3.0)
    return True


def _fallback_open_url(adb, serial: str, cfg: BrowserConfig, url: str, logger) -> bool:
    print("Opening via address bar fallback...")
    try:
        x, y = cfg.address_bar_tap
        if not _tap_strict(adb, serial, x, y, logger, "Address bar tap"):
            return False
        time.sleep(0.5)
        encoded = _encode_adb_text(url)
        adb.shell(f"input text {encoded}", device=serial, timeout=4.0)
        time.sleep(0.3)
        adb.shell("input keyevent 66", device=serial, timeout=3.0)  # Enter
        time.sleep(2.5)
        return True
    except Exception as exc:
        print(f"Fallback open failed: {exc}")
        if logger:
            logger.error("Fallback open failed: %s", exc)
        return False


def _confirm_page_loaded(adb, serial: str, url: str, logger) -> bool:
    target = _canonical_domain(url)
    for attempt in range(1, 4):
        xml = _dump_ui(adb, serial, logger)
        lower = xml.lower()

        if not xml:
            time.sleep(0.6)
            continue

        if _looks_like_google(lower):
            if logger:
                logger.info("Confirmation attempt %s: still on Google/home", attempt)
            time.sleep(0.7)
            continue

        if target and target in lower:
            print(f"Target domain detected: {target} (attempt {attempt})")
            if logger:
                logger.info("Target domain detected on attempt %s", attempt)
            return True

        if _site_specific_hit(lower):
            print(f"Site-specific marker detected (attempt {attempt}).")
            if logger:
                logger.info("Site-specific marker detected attempt=%s", attempt)
            return True

        time.sleep(0.8)

    if logger:
        logger.info("Page confirmation failed for domain=%s", target)
    return False


def _dump_ui(adb, serial: str, logger) -> str:
    try:
        adb.shell("uiautomator dump /sdcard/browser_visit.xml", device=serial, timeout=6.0)
        xml = adb.shell("cat /sdcard/browser_visit.xml", device=serial, timeout=4.0) or ""
        return xml
    except TimeoutExpired as exc:
        if logger:
            logger.debug("UI dump timeout (visit): %s", exc)
        return ""
    except Exception as exc:
        if logger:
            logger.debug("UI dump failed (visit): %s", exc)
        return ""


def _looks_like_google(lower_xml: str) -> bool:
    home_markers = [
        "google.com",
        "search or type web address",
        "discover",
        "articles for you",
        "before you continue to google",
    ]
    return any(m in lower_xml for m in home_markers)


def _site_specific_hit(lower_xml: str) -> bool:
    markers = [
        "u.today",  # domain marker
        "u.today news",
        "blockchain reporter",
        "blockchainreporter.net",
        "crypto news",
    ]
    return any(m in lower_xml for m in markers)


def _canonical_domain(url: str) -> Optional[str]:
    m = re.search(r"https?://([^/]+)/?", url)
    if not m:
        return None
    host = m.group(1).lower()
    # strip www.
    return host[4:] if host.startswith("www.") else host


def _normalize_url(url: str | None) -> str:
    if not url:
        return ""
    candidate = url.strip()
    if not candidate:
        return ""
    if not candidate.startswith("http://") and not candidate.startswith("https://"):
        candidate = "https://" + candidate
    return candidate


def _encode_adb_text(text: str) -> str:
    safe = text.replace('"', '\\"')
    return safe.replace(" ", "%s")


def _tap_strict(adb, serial: str, x: int, y: int, logger, label: str) -> bool:
    try:
        result = adb.shell(f"input tap {x} {y}", device=serial, timeout=5.0, return_proc=True)
        if result.returncode != 0:
            print(f"{label} failed (rc={result.returncode})")
            if logger:
                logger.error(
                    "%s failed rc=%s stdout=%s stderr=%s",
                    label,
                    result.returncode,
                    result.stdout.strip(),
                    result.stderr.strip(),
                )
            return False
        if logger:
            logger.info(
                "%s at %s,%s rc=%s stdout=%s stderr=%s",
                label,
                x,
                y,
                result.returncode,
                result.stdout.strip(),
                result.stderr.strip(),
            )
        return True
    except Exception as exc:
        print(f"{label} failed: {exc}")
        if logger:
            logger.error("%s failed: %s", label, exc)
        return False


# Human-like post-confirmation behavior --------------------------------------
def _simulate_human_browsing(adb, serial: str, logger) -> None:
    try:
        scrolls = random.randint(1, 3)
        print(f"Page confirmed. Starting light human behavior... (scrolls={scrolls})")
        if logger:
            logger.info("Human behavior: %s scrolls planned", scrolls)

        # initial pause
        pause = _random_pause(0.8, 2.4)
        print(f"Waiting {pause:.2f}s before first scroll...")
        time.sleep(pause)

        for idx in range(1, scrolls + 1):
            wait = _random_pause(0.4, 1.4)
            print(f"Waiting {wait:.2f}s before scroll {idx}/{scrolls}...")
            time.sleep(wait)
            _random_scroll(adb, serial, logger, idx, scrolls)

        tail = _random_pause(0.5, 1.8)
        print(f"Human-like browsing finished. Final pause {tail:.2f}s.")
        if logger:
            logger.info("Human behavior finished; final pause %.2fs", tail)
        time.sleep(tail)
    except Exception as exc:
        print(f"Human behavior simulation skipped due to error: {exc}")
        if logger:
            logger.debug("Human behavior simulation error: %s", exc)


def _random_pause(min_s: float, max_s: float) -> float:
    return random.uniform(min_s, max_s)


def _random_scroll(adb, serial: str, logger, idx: int, total: int) -> None:
    width_center = 500
    center_jitter = random.randint(-80, 80)
    start_x = max(200, width_center + center_jitter)
    start_y = random.randint(1300, 1650)
    end_y = random.randint(600, 900)
    duration = random.randint(280, 520)  # milliseconds

    print(f"Performing scroll {idx}/{total} ... (x={start_x}, y1={start_y}->y2={end_y}, dur={duration}ms)")
    if logger:
        logger.info(
            "Scroll %s/%s x=%s y1=%s y2=%s dur=%sms",
            idx,
            total,
            start_x,
            start_y,
            end_y,
            duration,
        )
    try:
        adb.shell(f"input swipe {start_x} {start_y} {start_x} {end_y} {duration}", device=serial, timeout=4.0, return_proc=True)
    except Exception as exc:
        print(f"Scroll {idx} failed: {exc}")
        if logger:
            logger.debug("Scroll %s failed: %s", idx, exc)

