from __future__ import annotations

import random
import re
import time
from subprocess import TimeoutExpired
from typing import Optional
import xml.etree.ElementTree as ET

from app.features.browser.config import BrowserConfig, load_browser_config


def handle_post_visit_page(
    adb,
    serial: str | None,
    logger=None,
    config: BrowserConfig | None = None,
) -> None:
    """
    Optional post-visit behavior after a successful external-page open.
    This helper is best-effort only and must never fail the main search flow.
    """
    cfg = config or load_browser_config()
    if not adb or not serial:
        return

    dwell_seconds = random.uniform(10.0, 20.0)
    start_ts = time.time()
    cookie_accepted = False
    scrolls_done = 0

    print(f"Post-visit behavior starting; target dwell {dwell_seconds:.1f}s")
    if logger:
        logger.info("Post-visit behavior starting dwell=%.2fs", dwell_seconds)

    try:
        cookie_accepted = _try_accept_cookie_banner(adb, serial, logger)
    except Exception as exc:
        if logger:
            logger.debug("Cookie handling attempt failed (non-fatal): %s", exc)

    planned_scrolls = 1 if random.random() < 0.65 else 2
    scroll_milestones = [dwell_seconds * 0.35]
    if planned_scrolls == 2:
        scroll_milestones.append(dwell_seconds * 0.72)

    milestone_index = 0
    while True:
        elapsed = time.time() - start_ts
        remaining = dwell_seconds - elapsed
        if remaining <= 0:
            break

        pause_for = min(random.uniform(1.4, 3.2), remaining)
        time.sleep(pause_for)

        elapsed = time.time() - start_ts
        while milestone_index < len(scroll_milestones) and elapsed >= scroll_milestones[milestone_index]:
            try:
                if _perform_small_down_scroll(adb, serial, logger):
                    scrolls_done += 1
            except Exception as exc:
                if logger:
                    logger.debug("Post-visit scroll failed (non-fatal): %s", exc)
            milestone_index += 1

            cooldown = dwell_seconds - (time.time() - start_ts)
            if cooldown > 0:
                time.sleep(min(random.uniform(0.6, 1.2), cooldown))

    total_dwell = time.time() - start_ts
    print(
        f"Post-visit behavior finished. cookie_accepted={cookie_accepted} "
        f"scrolls={scrolls_done} dwell={total_dwell:.1f}s"
    )
    if logger:
        logger.info(
            "Post-visit finished cookie_accepted=%s scrolls=%s dwell=%.2fs cfg_source=%s",
            cookie_accepted,
            scrolls_done,
            total_dwell,
            getattr(cfg, "config_source", None),
        )


def _try_accept_cookie_banner(adb, serial: str, logger=None) -> bool:
    xml = _dump_post_visit_ui(adb, serial, logger)
    if not xml:
        print("Cookie handling: no UI dump available.")
        if logger:
            logger.info("Cookie handling skipped: UI dump unavailable")
        return False

    candidates = _find_cookie_accept_candidates(xml)
    if not candidates:
        print("Cookie handling: no positive consent candidate found.")
        if logger:
            logger.info("Cookie handling: no consent candidate found")
        return False

    print(f"Cookie handling: trying {len(candidates)} candidate(s).")
    for idx, candidate in enumerate(candidates[:4], start=1):
        x, y = candidate["center"]
        label = candidate["text"][:80]
        print(f"Cookie handling tap {idx}: '{label}' at {x},{y}")
        if _tap_point(adb, serial, x, y, logger, f"Cookie tap {idx}"):
            time.sleep(random.uniform(0.5, 1.2))
            if logger:
                logger.info("Cookie accepted via candidate=%s text=%s", idx, label)
            return True

    print("Cookie handling attempted but not accepted.")
    if logger:
        logger.info("Cookie handling tried candidates but no successful tap")
    return False


def _find_cookie_accept_candidates(xml: str) -> list[dict]:
    try:
        tree = ET.fromstring(xml)
    except Exception:
        return []

    positives = (
        "accept",
        "accept all",
        "accept cookies",
        "agree",
        "i agree",
        "yes",
        "allow",
        "allow all",
        "allow cookies",
        "consent",
        "got it",
        "continue",
        "ok",
        "okay",
        "yes, i agree",
        "yes i agree",
        "\u05d0\u05d9\u05e9\u05d5\u05e8",
        "\u05de\u05e1\u05db\u05d9\u05dd",
        "\u05d0\u05e0\u05d9 \u05de\u05e1\u05db\u05d9\u05dd",
        "\u05e7\u05d1\u05dc \u05d4\u05db\u05dc",
        "aceptar",
        "accepter",
        "akzeptieren",
    )
    negatives = (
        "reject",
        "decline",
        "deny",
        "manage",
        "settings",
        "preferences",
        "necessary",
        "only essential",
        "customize",
        "read more",
        "learn more",
        "not now",
        "later",
        "no thanks",
    )

    nodes = list(tree.iter())
    parent_map = {child: parent for parent in nodes for child in parent}
    screen_w, screen_h = _infer_screen_size(nodes)
    found: list[dict] = []

    for node in nodes:
        raw_text = f"{node.attrib.get('text', '')} {node.attrib.get('content-desc', '')}"
        text = re.sub(r"\s+", " ", raw_text.strip().lower())
        if not text:
            continue
        if any(n in text for n in negatives):
            continue
        matched_positives = [p for p in positives if p in text]
        if not matched_positives:
            continue

        node_bounds = _parse_bounds(node.attrib.get("bounds", ""))
        if not node_bounds:
            continue

        ancestor_target = _find_clickable_ancestor_center(node, parent_map)
        if ancestor_target:
            bounds = ancestor_target["bounds"]
            target_class = ancestor_target["class_name"]
            has_clickable_ancestor = True
        else:
            bounds = node_bounds
            target_class = node.attrib.get("class", "").lower()
            has_clickable_ancestor = False

        if not bounds:
            continue
        x1, y1, x2, y2 = bounds
        width = x2 - x1
        height = y2 - y1
        if width <= 0 or height <= 0:
            continue

        # Skip giant containers; prefer actual button-sized targets.
        if width > int(screen_w * 0.95) and height > int(screen_h * 0.22):
            continue

        cx, cy = _cookie_tap_point_from_bounds(bounds, prefer_lower=has_clickable_ancestor)
        center_y = y1 + (height // 2)

        clickable = node.attrib.get("clickable", "false") == "true"
        klass = node.attrib.get("class", "").lower()

        score = 0
        if has_clickable_ancestor:
            score += 6
        elif clickable:
            score += 3
        if "button" in target_class or "button" in klass:
            score += 4
        if len(text) <= 30:
            score += 1
        if center_y > int(screen_h * 0.75):
            score += 4
        elif center_y > int(screen_h * 0.60):
            score += 3
        elif center_y > int(screen_h * 0.45):
            score += 2
        if "accept all" in matched_positives:
            score += 4
        elif any(token in matched_positives for token in ("accept", "agree", "allow")):
            score += 2
        else:
            score += 1

        found.append(
            {
                "score": score,
                "text": text,
                "center": (cx, cy),
                "clickable": clickable,
                "used_clickable_ancestor": has_clickable_ancestor,
                "target_class": target_class,
            }
        )

    found.sort(key=lambda item: (-item["score"], -item["center"][1]))
    return found


def _perform_small_down_scroll(adb, serial: str, logger=None) -> bool:
    try:
        adb.shell("input swipe 520 1560 520 1240 260", device=serial, timeout=3.5, return_proc=True)
        print("Post-visit: small scroll performed.")
        if logger:
            logger.info("Post-visit small scroll performed")
        return True
    except Exception as exc:
        print(f"Post-visit: small scroll skipped ({exc})")
        if logger:
            logger.debug("Post-visit small scroll skipped: %s", exc)
        return False


def _tap_point(adb, serial: str, x: int, y: int, logger=None, label: Optional[str] = None) -> bool:
    tap_label = label or "tap"
    try:
        result = adb.shell(f"input tap {x} {y}", device=serial, timeout=5.0, return_proc=True)
        if result.returncode != 0:
            if logger:
                logger.debug(
                    "%s failed rc=%s stdout=%s stderr=%s",
                    tap_label,
                    result.returncode,
                    result.stdout.strip(),
                    result.stderr.strip(),
                )
            return False
        return True
    except Exception as exc:
        if logger:
            logger.debug("%s exception: %s", tap_label, exc)
        return False


def _dump_post_visit_ui(adb, serial: str, logger=None) -> str:
    try:
        adb.shell("uiautomator dump /sdcard/browser_post_visit.xml", device=serial, timeout=6.0)
        xml = adb.shell("cat /sdcard/browser_post_visit.xml", device=serial, timeout=4.0) or ""
        return xml
    except TimeoutExpired as exc:
        if logger:
            logger.debug("Post-visit UI dump timeout: %s", exc)
        return ""
    except Exception as exc:
        if logger:
            logger.debug("Post-visit UI dump failed: %s", exc)
        return ""


def _infer_screen_size(nodes: list[ET.Element]) -> tuple[int, int]:
    max_x = 1080
    max_y = 1920
    for node in nodes:
        bounds = _parse_bounds(node.attrib.get("bounds", ""))
        if not bounds:
            continue
        _, _, x2, y2 = bounds
        if x2 > max_x:
            max_x = x2
        if y2 > max_y:
            max_y = y2
    return max_x, max_y


def _find_clickable_ancestor_center(node: ET.Element, parent_map: dict[ET.Element, ET.Element]) -> Optional[dict]:
    current: Optional[ET.Element] = node
    depth = 0
    while current is not None and depth <= 7:
        clickable = current.attrib.get("clickable", "false") == "true"
        bounds = _parse_bounds(current.attrib.get("bounds", ""))
        if clickable and bounds:
            x1, y1, x2, y2 = bounds
            if x2 > x1 and y2 > y1:
                return {
                    "center": ((x1 + x2) // 2, (y1 + y2) // 2),
                    "bounds": bounds,
                    "class_name": current.attrib.get("class", "").lower(),
                }
        current = parent_map.get(current)
        depth += 1
    return None


def _cookie_tap_point_from_bounds(bounds: tuple[int, int, int, int], prefer_lower: bool = False) -> tuple[int, int]:
    x1, y1, x2, y2 = bounds
    width = x2 - x1
    height = y2 - y1
    if width <= 0 or height <= 0:
        return x1, y1

    tap_x = x1 + (width // 2)
    if prefer_lower:
        tap_y = y1 + int(height * 0.60)
    else:
        tap_y = y1 + (height // 2)

    min_x = x1 + 1 if width > 2 else x1
    max_x = x2 - 1 if width > 2 else x2
    min_y = y1 + 1 if height > 2 else y1
    max_y = y2 - 1 if height > 2 else y2

    tap_x = max(min_x, min(max_x, tap_x))
    tap_y = max(min_y, min(max_y, tap_y))
    return tap_x, tap_y


def _parse_bounds(bounds: str):
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds or "")
    if not m:
        return None
    return tuple(map(int, m.groups()))
