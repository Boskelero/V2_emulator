from __future__ import annotations

import time
import re
from subprocess import TimeoutExpired
from typing import Optional

from app.features.browser.config import BrowserConfig, load_browser_config
from app.features.browser.actions.data_loader import _get_random_website
from app.features.browser.actions.post_visit import handle_post_visit_page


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
            try:
                handle_post_visit_page(adb, serial, logger=logger, config=cfg)
            except Exception as exc:
                print(f"Post-visit helper failed (non-fatal): {exc}")
                if logger:
                    logger.warning("Post-visit helper failed (non-fatal): %s", exc)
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
                try:
                    handle_post_visit_page(adb, serial, logger=logger, config=cfg)
                except Exception as exc:
                    print(f"Post-visit helper failed (non-fatal): {exc}")
                    if logger:
                        logger.warning("Post-visit helper failed (non-fatal): %s", exc)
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

