from __future__ import annotations

import random
import re
import time
from typing import Optional
from subprocess import TimeoutExpired
import xml.etree.ElementTree as ET

from app.features.browser.config import BrowserConfig, load_browser_config
from app.features.browser.actions.setup import _handle_google_consent


def browser_search(
    query: Optional[str] = None,
    *,
    adb,
    serial: str | None,
    logger=None,
    config: BrowserConfig | None = None,
) -> bool:
    cfg = config or load_browser_config()
    if not adb or not serial:
        print("No ADB device available; cannot run search.")
        return False

    q = query or _choose_random_keyword(cfg)
    if logger:
        logger.info("browser_search starting query=%s", q)
    print(f"Starting Google search for: {q}")

    if not _ensure_chrome_foreground(adb, serial, cfg, logger):
        return False

    if not _ensure_google_home(adb, serial, cfg, logger):
        return False

    if not _launch_search_via_intent(adb, serial, cfg, q, logger):
        print("Intent search not confirmed; using tap/type fallback...")
        if not _submit_google_search(adb, serial, cfg, q, logger):
            return False
        if not _confirm_results_loaded(adb, serial, q, logger):
            return False

    if not _open_first_result(adb, serial, q, cfg, logger):
        return False

    if _confirm_target_opened(adb, serial, logger):
        print("Search target opened successfully.")
        if logger:
            logger.info("Search target opened successfully")
        return True

    print("Target page not confirmed after click.")
    if logger:
        logger.warning("Target page not confirmed after click")
    return False


# Helpers -----------------------------------------------------------------
def _ensure_chrome_foreground(adb, serial: str, cfg: BrowserConfig, logger) -> bool:
    try:
        result = adb.shell(
            f"am start -n {cfg.browser_package}/{cfg.launch_activity}",
            device=serial,
            timeout=8.0,
            return_proc=True,
        )
        if logger:
            logger.info("Chrome foreground rc=%s stdout=%s stderr=%s", result.returncode, result.stdout.strip(), result.stderr.strip())
        time.sleep(min(cfg.launch_wait_seconds, 3.0))
        return True
    except TimeoutExpired as exc:
        print(f"Chrome launch timed out after {exc.timeout}s: {exc.cmd}")
        if logger:
            logger.error("Chrome launch timeout: %s", exc)
        return False
    except Exception as exc:
        print(f"Failed to launch Chrome: {exc}")
        if logger:
            logger.error("Chrome launch failed: %s", exc)
        return False


def _ensure_google_home(adb, serial: str, cfg: BrowserConfig, logger) -> bool:
    if _confirm_google_loaded(adb, serial, logger):
        if _is_google_consent_present(adb, serial, logger):
            if not _handle_google_consent(adb, serial, cfg, logger):
                print("Consent handling failed; search aborted.")
                return False
        return True
    print("Navigating to google.com via intent...")
    intent_cmd = (
        f'am start -a android.intent.action.VIEW -d https://google.com '
        f'{cfg.browser_package}/{cfg.launch_activity}'
    )
    adb.shell(intent_cmd, device=serial, timeout=6.0, return_proc=True)
    time.sleep(3.0)
    if _confirm_google_loaded(adb, serial, logger):
        if _is_google_consent_present(adb, serial, logger):
            if not _handle_google_consent(adb, serial, cfg, logger):
                print("Consent handling failed; search aborted.")
                return False
        return True
    print("google.com not confirmed; search aborted.")
    if logger:
        logger.warning("google.com not confirmed for search flow")
    return False


def _launch_search_via_intent(adb, serial: str, cfg: BrowserConfig, query: str, logger) -> bool:
    encoded_q = _encode_query_for_url(query)
    url = f"https://www.google.com/search?q={encoded_q}"
    print("Launching Google search via intent...")
    intent_cmd = (
        f'am start -a android.intent.action.VIEW -d "{url}" '
        f'{cfg.browser_package}/{cfg.launch_activity}'
    )
    try:
        adb.shell(intent_cmd, device=serial, timeout=6.0, return_proc=True)
    except Exception as exc:
        print(f"Intent launch failed: {exc}")
        if logger:
            logger.error("Intent launch failed: %s", exc)
        return False

    time.sleep(3.0)
    if _is_google_consent_present(adb, serial, logger):
        if not _handle_google_consent(adb, serial, cfg, logger):
            print("Consent handling failed; search aborted.")
            return False
        # re-check after consent
        time.sleep(1.0)

    if _confirm_results_loaded(adb, serial, query, logger):
        print("Google search results confirmed via intent.")
        return True

    print("Intent search not confirmed.")
    return False


def _submit_google_search(adb, serial: str, cfg: BrowserConfig, query: str, logger) -> bool:
    try:
        x, y = cfg.search_field_tap
        print(f"Tapping search field at {x},{y}")
        if not _tap_strict(adb, serial, x, y, logger, "Search field tap"):
            return False
        time.sleep(0.5)
        print("Typing query...")
        encoded = _encode_adb_text(query)
        adb.shell(f"input text {encoded}", device=serial, timeout=4.0)
        time.sleep(0.3)
        print("Submitting search (Enter)...")
        adb.shell("input keyevent 66", device=serial, timeout=3.0)
        time.sleep(2.0)
        return True
    except Exception as exc:
        print(f"Submit search failed: {exc}")
        if logger:
            logger.error("Submit search failed: %s", exc)
        return False


def _confirm_results_loaded(adb, serial: str, query: str, logger) -> bool:
    for attempt in range(1, 4):
        xml = _dump_ui(adb, serial, logger)
        lower = xml.lower()
        query_hit = query.lower() in lower
        results_markers = any(m in lower for m in ("images", "videos", "news", "maps", "results", "shopping", "tools"))
        if query_hit or results_markers:
            print(f"Search results detected (attempt {attempt}). query_hit={query_hit} markers={results_markers}")
            if logger:
                logger.info("Search results detected attempt=%s query_hit=%s markers=%s", attempt, query_hit, results_markers)
            return True
        time.sleep(1.0)
    print("Search results not detected.")
    if logger:
        logger.warning("Search results not detected after attempts")
    return False


def _open_first_result(adb, serial: str, query: str, cfg: BrowserConfig, logger) -> bool:
    print("Looking for first result...")
    for attempt in range(1, 4):
        xml = _dump_ui(adb, serial, logger)
        bounds = _find_result_bounds(xml, query)
        if bounds:
            x, y = bounds
            print(f"Tapping result at {x},{y} (attempt {attempt})")
            if _tap_strict(adb, serial, x, y, logger, f"Result tap attempt {attempt}"):
                time.sleep(2.0)
                return True
        _scroll_results_page(adb, serial, logger)
    print("Failed to find a suitable result to tap.")
    if logger:
        logger.warning("No suitable search result found to tap")
    return False


def _confirm_target_opened(adb, serial: str, logger) -> bool:
    time.sleep(2.0)
    xml = _dump_ui(adb, serial, logger)
    lower = xml.lower()
    google_results_markers = any(m in lower for m in ("images", "videos", "news", "maps", "results", "shopping", "tools"))
    google_domain = "google.com" in lower or "google search" in lower
    has_back_button = "back" in lower or "navigate up" in lower

    text_nodes = _extract_text_nodes(xml)

    if not google_domain and not google_results_markers and text_nodes:
        if logger:
            logger.info("Target confirmed: non-google content with text nodes.")
        return True

    if has_back_button and not google_domain and text_nodes:
        if logger:
            logger.info("Target confirmed via back button and non-google text nodes.")
        return True

    if logger:
        logger.info("Still on Google results/domain; target not confirmed.")
    return False


def _scroll_results_page(adb, serial: str, logger):
    try:
        adb.shell("input swipe 500 1500 500 500 300", device=serial, timeout=3.0, return_proc=True)
        time.sleep(0.8)
    except Exception as exc:
        if logger:
            logger.debug("Scroll failed: %s", exc)


def _find_result_bounds(xml: str, query: str):
    try:
        tree = ET.fromstring(xml)
    except Exception:
        return None

    nodes = list(tree.iter())
    q = query.lower()
    banned_substrings = (
        "google", "images", "videos", "maps", "settings", "tools",
        "before you continue", "accept all", "reject all", "more options", "read more", "privacy", "preferences"
    )

    title_candidates = []
    clickable_candidates = []

    rejected_samples = []

    for node in nodes:
        b = node.attrib.get("bounds", "")
        box = _parse_bounds(b)
        if not box:
            continue
        x1, y1, x2, y2 = box
        width = x2 - x1
        height = y2 - y1
        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2

        if cy < 500:  # avoid top chrome/search box
            continue
        if cx < 150:  # avoid far-left gutters/margins
            continue
        if width < 200 or height < 40:  # reject tiny wrappers/side controls
            continue

        text = (node.attrib.get("text", "") + " " + node.attrib.get("content-desc", "")).strip().lower()
        if not text:
            continue
        if any(bad in text for bad in banned_substrings):
            if len(rejected_samples) < 3:
                rejected_samples.append(text[:80])
            continue
        if len(text) < 10 or len(text) > 220:
            continue

        query_hit = q in text
        url_like = "http" in text or "." in text
        headline_like = len(text) > 25 and " " in text

        score = 0
        if query_hit:
            score += 3
        if headline_like:
            score += 2
        if url_like:
            score += 1
        if width > 400:
            score += 1

        entry = (score, cy, -width, cx, (cx, cy), text, b)

        if headline_like:
            title_candidates.append(entry)
        elif node.attrib.get("clickable", "false") == "true" and score > 0:
            clickable_candidates.append(entry)

    if title_candidates:
        title_candidates.sort(key=lambda c: (-c[0], c[1], c[2]))
        chosen = title_candidates[0]
        print(f"Chosen result title target: text='{chosen[5][:80]}...' bounds={chosen[6]} center={chosen[4]} score={chosen[0]}")
        return chosen[4]

    if clickable_candidates:
        clickable_candidates.sort(key=lambda c: (-c[0], c[1], c[2]))
        chosen = clickable_candidates[0]
        print(f"Chosen clickable fallback target: text='{chosen[5][:80]}...' bounds={chosen[6]} center={chosen[4]} score={chosen[0]}")
        return chosen[4]

    print(f"No result title or clickable fallback found. title_candidates=0 clickable_candidates=0")
    if rejected_samples:
        print(f"Sample rejected texts: {rejected_samples}")
    return None


def _bounds_to_center(bounds: str):
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds or "")
    if not m:
        return None
    x1, y1, x2, y2 = map(int, m.groups())
    return (x1 + x2) // 2, (y1 + y2) // 2


def _parse_bounds(bounds: str):
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds or "")
    if not m:
        return None
    return tuple(map(int, m.groups()))


def _tap_strict(adb, serial: str, x: int, y: int, logger, label: str) -> bool:
    try:
        result = adb.shell(f"input tap {x} {y}", device=serial, timeout=5.0, return_proc=True)
        if result.returncode != 0:
            print(f"{label} failed (rc={result.returncode})")
            if logger:
                logger.error("%s failed rc=%s stdout=%s stderr=%s", label, result.returncode, result.stdout.strip(), result.stderr.strip())
            return False
        if logger:
            logger.info("%s at %s,%s rc=%s stdout=%s stderr=%s", label, x, y, result.returncode, result.stdout.strip(), result.stderr.strip())
        return True
    except Exception as exc:
        print(f"{label} failed: {exc}")
        if logger:
            logger.error("%s failed: %s", label, exc)
        return False


def _dump_ui(adb, serial: str, logger) -> str:
    try:
        adb.shell("uiautomator dump /sdcard/browser_search.xml", device=serial, timeout=6.0)
        xml = adb.shell("cat /sdcard/browser_search.xml", device=serial, timeout=4.0) or ""
        return xml
    except TimeoutExpired as exc:
        if logger:
            logger.debug("UI dump timeout: %s", exc)
        return ""
    except Exception as exc:
        if logger:
            logger.debug("UI dump failed: %s", exc)
        return ""


def _choose_random_keyword(cfg: BrowserConfig) -> str:
    return random.choice(cfg.search_keywords)


def _confirm_google_loaded(adb, serial: str, logger) -> bool:
    try:
        adb.shell("uiautomator dump /sdcard/browser_search_nav.xml", device=serial, timeout=6.0)
        xml = adb.shell("cat /sdcard/browser_search_nav.xml", device=serial, timeout=4.0) or ""
    except Exception as exc:
        if logger:
            logger.debug("google.com confirmation dump failed: %s", exc)
        return False
    lower = xml.lower()
    url_markers = ["https://www.google.com", "http://www.google.com", "google.com/", "google.com"]
    consent_base = ["before you continue to google"]
    consent_actions = ["accept all", "reject all", "more options", "read more"]
    url_hit = any(m in lower for m in url_markers)
    consent_hit = any(b in lower for b in consent_base) and any(a in lower for a in consent_actions)
    if url_hit:
        if logger:
            logger.info("google.com confirmed via URL marker (search flow)")
        return True
    if consent_hit:
        if logger:
            logger.info("google.com confirmed via consent screen marker (search flow)")
        return True
    return False


def _extract_text_nodes(xml: str):
    try:
        tree = ET.fromstring(xml)
    except Exception:
        return []
    texts = []
    for node in tree.iter():
        t = node.attrib.get("text", "").strip()
        d = node.attrib.get("content-desc", "").strip()
        if t:
            texts.append(t.lower())
        if d:
            texts.append(d.lower())
    return texts


def _is_google_consent_present(adb, serial: str, logger) -> bool:
    try:
        adb.shell("uiautomator dump /sdcard/browser_search_consent.xml", device=serial, timeout=6.0)
        xml = adb.shell("cat /sdcard/browser_search_consent.xml", device=serial, timeout=4.0) or ""
    except Exception as exc:
        if logger:
            logger.debug("Consent presence dump failed: %s", exc)
        return False
    lower = xml.lower()
    consent_base = "before you continue to google" in lower
    consent_actions = any(a in lower for a in ("accept all", "reject all", "more options", "read more"))
    detected = consent_base and consent_actions
    if logger:
        if detected:
            logger.info("Google consent popup detected")
        else:
            logger.info("Google consent popup not present; continuing search")
    return detected


def _encode_adb_text(text: str) -> str:
    # Replace spaces with %s for adb input; escape quotes
    safe = text.replace('"', '\\"')
    return safe.replace(" ", "%s")


def _encode_query_for_url(text: str) -> str:
    return re.sub(r"\s+", "+", text.strip())
