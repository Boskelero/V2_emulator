from __future__ import annotations

import random
import re
import time
from typing import Optional
from subprocess import TimeoutExpired
import xml.etree.ElementTree as ET

from app.features.browser.config import BrowserConfig, load_browser_config
from app.features.browser.actions.setup import _handle_google_consent
from app.features.browser.actions.data_loader import _get_random_search_term, _normalize_search_text
from app.features.browser.actions.post_visit import handle_post_visit_page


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

    q = _normalize_search_text(query or _get_random_search_term(logger))
    if not q:
        q = _normalize_search_text(_get_random_search_term(logger))
    if not q:
        q = "latest crypto news"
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
        try:
            handle_post_visit_page(adb, serial, logger=logger, config=cfg)
        except Exception as exc:
            print(f"Post-visit helper failed (non-fatal): {exc}")
            if logger:
                logger.warning("Post-visit helper failed (non-fatal): %s", exc)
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
    tapped_blacklist: set[tuple[int, int, str]] = set()

    for attempt in range(1, 4):
        xml = _dump_ui(adb, serial, logger)
        diagnostics: dict = {}
        candidates = _find_result_candidates(xml, query, logger, diagnostics=diagnostics)
        empty_text_retry_count = 0
        while not candidates and empty_text_retry_count < 2 and _should_retry_empty_text_dump(diagnostics):
            empty_text_retry_count += 1
            pause = random.uniform(0.8, 1.2)
            print(
                f"Transient empty-text UI dump detected; retry {empty_text_retry_count}/2 "
                f"after {pause:.1f}s..."
            )
            if logger:
                logger.info(
                    "Transient empty_text dump detected; retrying candidate extraction %s/2 after %.2fs. diagnostics=%s",
                    empty_text_retry_count,
                    pause,
                    diagnostics,
                )
            time.sleep(pause)
            xml = _dump_ui(adb, serial, logger)
            diagnostics = {}
            candidates = _find_result_candidates(xml, query, logger, diagnostics=diagnostics)

        recovery_scroll_used = False
        if not candidates and _should_retry_empty_text_dump(diagnostics):
            recovery_scroll_used = True
            print("Still empty-text heavy after retries; doing one recovery scroll and immediate re-dump...")
            if logger:
                logger.info(
                    "Still empty_text-heavy after retries; running one recovery scroll + immediate re-dump. diagnostics=%s",
                    diagnostics,
                )
            _scroll_results_page(adb, serial, logger)
            xml = _dump_ui(adb, serial, logger)
            diagnostics = {}
            candidates = _find_result_candidates(xml, query, logger, diagnostics=diagnostics)

        if not candidates:
            if recovery_scroll_used:
                print(f"No candidates in cycle {attempt} after recovery scroll; continuing...")
                if logger:
                    logger.info("No candidates after recovery scroll in cycle=%s", attempt)
            else:
                print(f"No candidates in cycle {attempt}; scrolling...")
                _scroll_results_page(adb, serial, logger)
            continue

        tapped_this_cycle = 0
        for rank, candidate in enumerate(candidates, start=1):
            x, y = candidate["center"]
            key = (x, y, candidate["text"][:48])
            if key in tapped_blacklist:
                continue
            tapped_blacklist.add(key)
            tapped_this_cycle += 1

            print(
                f"Tapping result candidate {rank}/{len(candidates)} at {x},{y} "
                f"(cycle {attempt}) score={candidate['score']}"
            )
            if not _tap_strict(adb, serial, x, y, logger, f"Result tap attempt {attempt}.{rank}"):
                continue

            if _confirm_target_opened(adb, serial, logger):
                return True

            print("Tap landed but target not opened; trying next candidate in same cycle...")
            if logger:
                logger.info(
                    "Tap did not open target; continuing. cycle=%s rank=%s text=%s",
                    attempt,
                    rank,
                    candidate["text"][:120],
                )

        if tapped_this_cycle == 0:
            print(f"All candidates in cycle {attempt} were blacklisted; scrolling...")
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
    store_markers = (
        "google play",
        "play store",
        "app on google play",
        "download on the app store",
        "get the app",
        "open in app",
        "open in the app",
        "com.android.vending",
        "market://",
        "app store",
    )
    install_context = "install" in lower and any(
        k in lower for k in ("google play", "play store", "app store", "open in app", "get the app")
    )
    store_surface = any(m in lower for m in store_markers) or install_context
    if store_surface:
        if logger:
            logger.info("Store/app surface detected; target not confirmed.")
        return False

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
    candidates = _find_result_candidates(xml, query)
    if not candidates:
        return None
    chosen = candidates[0]
    print(
        "Chosen result target: "
        f"text='{chosen['text'][:80]}...' bounds={chosen['bounds']} center={chosen['center']} score={chosen['score']}"
    )
    return chosen["center"]


def _find_result_candidates(xml: str, query: str, logger=None, diagnostics: Optional[dict] = None) -> list[dict]:
    if diagnostics is not None:
        diagnostics.clear()

    try:
        tree = ET.fromstring(xml)
    except Exception:
        if diagnostics is not None:
            diagnostics.update({"entries_count": 0, "reject_counts": {}, "parse_error": True})
        return []

    nodes = list(tree.iter())
    q = query.lower()
    banned_substrings = (
        "google", "images", "videos", "maps", "settings", "tools",
        "before you continue", "accept all", "reject all", "more options", "read more", "privacy", "preferences",
        "ai overview", "people also ask", "related searches", "view corroboration links",
        "search inside", "more actions for this result",
        "install ", "google play", "play store", "app on google play",
        "download on the app store", "get the app", "open in app", "open in the app",
    )

    entries = []

    rejected_samples = []
    reject_counts: dict[str, int] = {}

    def _reject(reason: str, text: str) -> None:
        reject_counts[reason] = reject_counts.get(reason, 0) + 1
        if len(rejected_samples) < 6:
            rejected_samples.append(f"{reason}:{text[:80]}")

    parsed_nodes: list[tuple[ET.Element, str, tuple[int, int, int, int]]] = []
    for node in nodes:
        b = node.attrib.get("bounds", "")
        box = _parse_bounds(b)
        if box:
            parsed_nodes.append((node, b, box))

    for node, b, box in parsed_nodes:
        x1, y1, x2, y2 = box
        width = x2 - x1
        height = y2 - y1
        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2

        if cy < 500:  # avoid top chrome/search box without skipping most first viewport
            _reject("too_high", "")
            continue
        if cx < 150:  # avoid far-left gutters/margins
            _reject("too_left", "")
            continue
        if width < 200 or height < 40:  # reject tiny wrappers/side controls
            _reject("too_small", "")
            continue

        text = (node.attrib.get("text", "") + " " + node.attrib.get("content-desc", "")).strip().lower()
        if not text:
            _reject("empty_text", "")
            continue
        if any(bad in text for bad in banned_substrings):
            _reject("banned", text)
            continue
        if len(text) < 10 or len(text) > 220:
            _reject("text_len", text)
            continue

        entries.append(
            {
                "text": text,
                "bounds": b,
                "center": (cx, cy),
                "cx": cx,
                "cy": cy,
                "width": width,
                "height": height,
                "clickable": node.attrib.get("clickable", "false") == "true",
            }
        )

    if not entries:
        if diagnostics is not None:
            diagnostics.update({"entries_count": 0, "reject_counts": dict(reject_counts), "no_entries": True})
        print("No candidate entries after basic filtering.")
        if rejected_samples:
            print(f"Sample rejected texts: {rejected_samples}")
        return []

    title_candidates = []
    clickable_candidates = []

    for entry in entries:
        text = entry["text"]
        query_hit = q in text
        url_like = _looks_like_domain_or_url(text)
        source_support = url_like or _has_nearby_source_hint(entries, entry)
        headline_like = len(text) > 25 and " " in text
        branded_title_like = _looks_like_branded_source_title(text)

        summary_like = _looks_like_summary_text(text)
        words_count = len(text.split())
        sentence_like = words_count >= 12 and any(ch in text for ch in (".", ",", ";", ":"))
        if (summary_like or sentence_like) and not source_support and not entry["clickable"]:
            _reject("summary_without_source", text)
            continue
        if headline_like and not (source_support or entry["clickable"] or branded_title_like):
            _reject("title_no_source_support", text)
            continue

        score = 0
        if query_hit:
            score += 3
        if headline_like:
            score += 2
        if url_like:
            score += 1
        if entry["width"] > 400:
            score += 1
        if source_support:
            score += 2
        if entry["clickable"]:
            score += 1
        if summary_like:
            score -= 3
        if not source_support:
            score -= 1

        candidate = {
            "score": score,
            "center": entry["center"],
            "cy": entry["cy"],
            "width": entry["width"],
            "text": text,
            "bounds": entry["bounds"],
            "headline_like": headline_like,
            "branded_title_like": branded_title_like,
            "source_support": source_support,
            "clickable": entry["clickable"],
        }

        if headline_like and score >= 2 and (source_support or entry["clickable"] or branded_title_like):
            title_candidates.append(candidate)
        elif entry["clickable"] and score > 0:
            clickable_candidates.append(candidate)

    if title_candidates:
        if diagnostics is not None:
            diagnostics.update(
                {
                    "entries_count": len(entries),
                    "reject_counts": dict(reject_counts),
                    "candidate_type": "title",
                    "candidate_count": len(title_candidates),
                }
            )
        title_candidates.sort(key=lambda c: (-c["score"], c["cy"], -c["width"]))
        print("Top title candidates:")
        for idx, c in enumerate(title_candidates[:5], start=1):
            print(
                f"  {idx}) score={c['score']} center={c['center']} bounds={c['bounds']} "
                f"source_support={c['source_support']} text='{c['text'][:80]}...'"
            )
        return title_candidates[:5]

    if clickable_candidates:
        if diagnostics is not None:
            diagnostics.update(
                {
                    "entries_count": len(entries),
                    "reject_counts": dict(reject_counts),
                    "candidate_type": "clickable",
                    "candidate_count": len(clickable_candidates),
                }
            )
        clickable_candidates.sort(key=lambda c: (-c["score"], c["cy"], -c["width"]))
        print("Top clickable fallback candidates:")
        for idx, c in enumerate(clickable_candidates[:5], start=1):
            print(
                f"  {idx}) score={c['score']} center={c['center']} bounds={c['bounds']} "
                f"source_support={c['source_support']} text='{c['text'][:80]}...'"
            )
        return clickable_candidates[:5]

    print(f"No result title or clickable fallback found. title_candidates=0 clickable_candidates=0")
    if rejected_samples:
        print(f"Sample rejected texts: {rejected_samples}")
    if diagnostics is not None:
        diagnostics.update(
            {
                "entries_count": len(entries),
                "reject_counts": dict(reject_counts),
                "candidate_type": "none",
                "candidate_count": 0,
            }
        )
    if logger:
        logger.info("Result candidate selection empty. reject_counts=%s", reject_counts)
    return []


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


def _should_retry_empty_text_dump(diagnostics: Optional[dict]) -> bool:
    if not diagnostics:
        return False
    if int(diagnostics.get("entries_count", 0)) > 0:
        return False

    reject_counts = diagnostics.get("reject_counts") or {}
    if not reject_counts:
        return False

    empty_text_count = int(reject_counts.get("empty_text", 0))
    total_rejects = sum(int(v) for v in reject_counts.values())
    if total_rejects <= 0:
        return False

    return empty_text_count >= max(3, int(total_rejects * 0.7))


def _looks_like_domain_or_url(text: str) -> bool:
    t = (text or "").strip().lower()
    if not t:
        return False
    if "http://" in t or "https://" in t or "www." in t:
        return True
    if re.search(
        r"\b[a-z0-9-]+\.(com|org|net|io|co|gov|edu|ai|dev|app|info|news|me|us|uk|de|il|ru|fr|it|es|ca|au|jp|kr|cn|in|br|mx|nl|se|ch|be|pl|tv)\b",
        t,
    ):
        return True
    return False


def _looks_like_branded_source_title(text: str) -> bool:
    t = (text or "").strip().lower()
    if not t:
        return False

    for sep in (" | ", " - ", " : ", " / "):
        if sep in t:
            parts = [p.strip() for p in t.split(sep) if p.strip()]
            if len(parts) >= 2:
                tail_words = len(parts[-1].split())
                head_words = len(parts[0].split())
                if 1 <= tail_words <= 4 or 1 <= head_words <= 4:
                    return True
    return False


def _looks_like_summary_text(text: str) -> bool:
    t = re.sub(r"\s+", " ", (text or "").strip().lower())
    if not t:
        return False

    words = t.split()
    if len(words) < 8:
        return False

    summary_starts = {"to", "for", "in", "daily", "with", "by", "from", "while"}
    if words[0] in summary_starts and len(words) >= 9:
        return True

    if len(words) >= 20:
        return True

    if "." in t and len(words) >= 10:
        return True

    if re.search(r"[,:;]", t) and len(words) >= 12 and re.search(r"\b(are|is|can|should|helps|built|improve|increase|reduce|focus|include|includes)\b", t):
        return True

    return False


def _has_nearby_source_hint(entries: list[dict], entry: dict) -> bool:
    cy = entry["cy"]
    cx = entry["cx"]
    width = entry["width"]

    for other in entries:
        if other is entry:
            continue

        if abs(other["cy"] - cy) > 190:
            continue
        if abs(other["cx"] - cx) > 420:
            continue

        other_text = other["text"]
        if _looks_like_domain_or_url(other_text):
            return True

        # Lightweight source-line hint: short metadata-style lines.
        if len(other_text) <= 70 and other["width"] <= max(width + 120, 500):
            if any(sep in other_text for sep in (" | ", " - ", " / ")) and not _looks_like_summary_text(other_text):
                return True

    return False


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
