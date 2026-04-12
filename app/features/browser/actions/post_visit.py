from __future__ import annotations

import random
import re
import time
from subprocess import TimeoutExpired
from typing import Optional
import xml.etree.ElementTree as ET

from app.features.browser.config import BrowserConfig, load_browser_config

COOKIE_CONTAINER_SIGNALS = (
    "cookie",
    "cookies",
    "privacy",
    "consent",
    "your privacy",
    "we care about your privacy",
    "manage preferences",
    "privacy policy",
    "cookie policy",
    "partners",
    "vendors",
)

COOKIE_POSITIVES = (
    "accept",
    "accept all",
    "i accept",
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

COOKIE_NEGATIVES = (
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
    "list of partners",
    "vendors",
    "partners",
    "privacy policy",
    "cookie policy",
    "policy",
    "options",
    "purposes",
)

COOKIE_STRONG_LABELS = (
    "accept all",
    "i accept",
    "accept",
    "agree",
    "allow",
    "continue",
    "allow all",
    "accept cookies",
    "allow cookies",
)

COOKIE_WEAK_LABELS = (
    "yes",
    "ok",
    "okay",
    "got it",
    "consent",
    "yes, i agree",
    "yes i agree",
)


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
    cookie_checks_done = 0
    max_total_cookie_checks = 4  # initial + short pre-scroll retry + up to 2 during dwell
    post_scroll_cookie_checks_done = 0
    max_post_scroll_cookie_checks = 2
    scrolls_done = 0

    print(f"Post-visit behavior starting; target dwell {dwell_seconds:.1f}s")
    if logger:
        logger.info("Post-visit behavior starting dwell=%.2fs", dwell_seconds)

    def _attempt_cookie_check(reason: str) -> None:
        nonlocal cookie_accepted, cookie_checks_done
        if cookie_accepted or cookie_checks_done >= max_total_cookie_checks:
            return
        cookie_checks_done += 1
        print(f"Cookie check {cookie_checks_done}/{max_total_cookie_checks} ({reason})...")
        if logger:
            logger.info(
                "Cookie check %s/%s reason=%s",
                cookie_checks_done,
                max_total_cookie_checks,
                reason,
            )
        try:
            cookie_accepted = _try_accept_cookie_banner(adb, serial, logger)
        except Exception as exc:
            if logger:
                logger.debug("Cookie handling attempt failed (non-fatal): %s", exc)
        if cookie_accepted:
            print("Cookie accepted during post-visit.")
            if logger:
                logger.info("Cookie accepted during post-visit reason=%s", reason)

    _attempt_cookie_check("initial")

    if not cookie_accepted and cookie_checks_done < max_total_cookie_checks:
        pre_scroll_pause = random.uniform(0.5, 1.0)
        remaining = dwell_seconds - (time.time() - start_ts)
        if remaining > 0:
            time.sleep(min(pre_scroll_pause, remaining))
        _attempt_cookie_check("pre-scroll recheck")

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

            if (
                not cookie_accepted
                and post_scroll_cookie_checks_done < max_post_scroll_cookie_checks
                and cookie_checks_done < max_total_cookie_checks
            ):
                post_scroll_cookie_checks_done += 1
                recheck_pause = random.uniform(0.4, 0.9)
                remaining_for_recheck = dwell_seconds - (time.time() - start_ts)
                if remaining_for_recheck > 0:
                    time.sleep(min(recheck_pause, remaining_for_recheck))

                if post_scroll_cookie_checks_done == 1:
                    _attempt_cookie_check("after first scroll")
                else:
                    _attempt_cookie_check("later dwell recheck")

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

    container = _detect_cookie_container(xml, logger=logger)
    container_detected = container is not None
    container_bounds = container["bounds"] if container else None
    if container_detected:
        print(
            "Cookie/privacy container detected: "
            f"bounds={container_bounds} score={container['score']} text='{container['text'][:80]}'"
        )
        if logger:
            logger.info(
                "Cookie container detected bounds=%s score=%s text=%s",
                container_bounds,
                container["score"],
                container["text"][:120],
            )
    else:
        print("Cookie/privacy container not detected in current dump.")
        if logger:
            logger.info("Cookie container not detected in current dump")

    explicit_candidates = _find_cookie_accept_candidates(xml, logger=logger, container=container)
    explicit_count = len(explicit_candidates)
    fallback_used = False
    fallback_type = "none"
    fallback_domain = None
    candidates = explicit_candidates

    if not candidates and container_detected:
        fallback_candidates = _find_container_fallback_candidates(xml, container, logger=logger)
        if fallback_candidates:
            candidates = fallback_candidates
            fallback_used = True
            fallback_type = "container_fallback"
            print(f"Cookie handling: using {len(candidates)} in-container fallback candidate(s).")
            if logger:
                logger.info("Cookie handling using in-container fallback candidates count=%s", len(candidates))

    if not candidates and not container_detected:
        fallback_domain = _extract_current_host(xml)
        visual_fallback = _find_visual_cookie_fallback(xml, logger=logger, host=fallback_domain)
        if visual_fallback is not None:
            candidates = [visual_fallback]
            fallback_used = True
            fallback_type = "visual_cookie_fallback"
            print(
                "Cookie handling: using visual cookie fallback "
                f"bounds={visual_fallback['target_bounds']} tap={visual_fallback['center']} domain={fallback_domain}"
            )
            if logger:
                logger.info(
                    "fallback type=visual_cookie_fallback bounds=%s tap=%s domain=%s",
                    visual_fallback["target_bounds"],
                    visual_fallback["center"],
                    fallback_domain,
                )

    if logger:
        logger.info(
            "Cookie detection summary: container_detected=%s container_bounds=%s explicit_candidates=%s fallback_used=%s fallback_type=%s domain=%s final_candidates=%s",
            container_detected,
            container_bounds,
            explicit_count,
            fallback_used,
            fallback_type,
            fallback_domain,
            len(candidates),
        )

    if not candidates:
        if container_detected:
            print("Cookie handling: container detected, but no safe in-container accept candidate found.")
            if logger:
                logger.info("Cookie handling: container detected but no safe fallback candidate found")
        else:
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


def _find_cookie_accept_candidates(xml: str, logger=None, container: Optional[dict] = None) -> list[dict]:
    try:
        tree = ET.fromstring(xml)
    except Exception:
        return []

    nodes = list(tree.iter())
    parent_map = {child: parent for parent in nodes for child in parent}
    screen_w, screen_h = _infer_screen_size(nodes)
    container_bounds = container["bounds"] if container else None
    found: list[dict] = []

    for node in nodes:
        raw_text = f"{node.attrib.get('text', '')} {node.attrib.get('content-desc', '')}"
        text = re.sub(r"\s+", " ", raw_text.strip().lower())
        if not text:
            continue
        if any(n in text for n in COOKIE_NEGATIVES):
            continue
        if len(text) > 120:
            continue

        matched_positives = [p for p in COOKIE_POSITIVES if p in text]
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
        has_button_class = "button" in target_class or "button" in klass
        button_like_geometry = _looks_like_button_geometry(width, height, screen_w, screen_h)

        # Keep only button-like consent controls.
        if not (has_clickable_ancestor or has_button_class or button_like_geometry):
            continue

        in_container = False
        if container_bounds is not None:
            in_container = _bounds_overlap(bounds, container_bounds, margin=20)

        score = 0
        if has_clickable_ancestor:
            score += 6
        elif clickable:
            score += 3
        if has_button_class:
            score += 4
        if button_like_geometry:
            score += 2

        text_len = len(text)
        word_count = len(text.split())
        if text_len <= 14:
            score += 6
        elif text_len <= 30:
            score += 4
        elif text_len <= 40:
            score += 1
        elif text_len <= 70:
            score -= 4
        else:
            continue
        if word_count >= 9:
            score -= 3

        if center_y > int(screen_h * 0.82):
            score += 6
        elif center_y > int(screen_h * 0.68):
            score += 4
        elif center_y > int(screen_h * 0.55):
            score += 3
        elif center_y > int(screen_h * 0.40):
            score += 1
        else:
            score -= 2

        if container_bounds is not None:
            if in_container:
                score += 3
            else:
                score -= 2

        if any(token in matched_positives for token in COOKIE_STRONG_LABELS):
            score += 4
        elif any(token in matched_positives for token in COOKIE_WEAK_LABELS):
            score += 2
        else:
            score -= 2

        found.append(
            {
                "score": score,
                "text": text,
                "center": (cx, cy),
                "clickable": clickable,
                "used_clickable_ancestor": has_clickable_ancestor,
                "target_class": target_class,
                "target_bounds": bounds,
                "in_container": in_container,
            }
        )

    found.sort(key=lambda item: (-item["score"], -item["center"][1]))
    if found:
        print("Top cookie candidates:")
        for idx, candidate in enumerate(found[:3], start=1):
            print(
                f"  {idx}) score={candidate['score']} ancestor={candidate['used_clickable_ancestor']} "
                f"in_container={candidate['in_container']} bounds={candidate['target_bounds']} text='{candidate['text'][:80]}'"
            )
    if logger and found:
        for idx, candidate in enumerate(found[:3], start=1):
            logger.info(
                "Cookie candidate #%s score=%s ancestor=%s in_container=%s bounds=%s text=%s",
                idx,
                candidate["score"],
                candidate["used_clickable_ancestor"],
                candidate["in_container"],
                candidate["target_bounds"],
                candidate["text"][:120],
            )
    return found


def _detect_cookie_container(xml: str, logger=None) -> Optional[dict]:
    try:
        tree = ET.fromstring(xml)
    except Exception:
        return None

    nodes = list(tree.iter())
    if not nodes:
        return None

    parent_map = {child: parent for parent in nodes for child in parent}
    screen_w, screen_h = _infer_screen_size(nodes)
    found: list[dict] = []

    for node in nodes:
        raw_text = f"{node.attrib.get('text', '')} {node.attrib.get('content-desc', '')}"
        text = re.sub(r"\s+", " ", raw_text.strip().lower())
        if not text:
            continue
        matched_signals = [s for s in COOKIE_CONTAINER_SIGNALS if s in text]
        if not matched_signals:
            continue

        bounds = _find_large_ancestor_bounds(node, parent_map, screen_w, screen_h)
        if not bounds:
            bounds = _parse_bounds(node.attrib.get("bounds", ""))
        if not bounds:
            continue
        x1, y1, x2, y2 = bounds
        width = x2 - x1
        height = y2 - y1
        if width <= 0 or height <= 0:
            continue

        # Keep container detection conservative: must be reasonably sizable.
        if width < int(screen_w * 0.35) and height < int(screen_h * 0.08):
            continue

        score = 0
        if any(s in text for s in ("cookie", "cookies", "your privacy", "we care about your privacy")):
            score += 6
        if any(s in text for s in ("privacy", "consent")):
            score += 3
        if any(s in text for s in ("manage preferences", "partners", "vendors", "policy")):
            score += 2
        if width >= int(screen_w * 0.55):
            score += 3
        if height >= int(screen_h * 0.10):
            score += 2
        if y2 >= int(screen_h * 0.55):
            score += 2

        found.append(
            {
                "score": score,
                "bounds": bounds,
                "text": text,
                "signals": matched_signals,
            }
        )

    if not found:
        return None

    found.sort(key=lambda item: (-item["score"], -_bounds_area(item["bounds"])))
    best = found[0]
    if best["score"] < 5:
        return None

    if logger:
        logger.info(
            "Cookie container candidate selected score=%s bounds=%s text=%s signals=%s",
            best["score"],
            best["bounds"],
            best["text"][:120],
            best["signals"],
        )
    return best


def _find_container_fallback_candidates(xml: str, container: dict, logger=None) -> list[dict]:
    try:
        tree = ET.fromstring(xml)
    except Exception:
        return []

    container_bounds = container.get("bounds")
    if not container_bounds:
        return []

    nodes = list(tree.iter())
    screen_w, screen_h = _infer_screen_size(nodes)
    cx1, cy1, cx2, cy2 = container_bounds
    c_width = cx2 - cx1
    c_height = cy2 - cy1
    if c_width <= 0 or c_height <= 0:
        return []
    lower_half_start = cy1 + int(c_height * 0.50)

    found: list[dict] = []
    for node in nodes:
        bounds = _parse_bounds(node.attrib.get("bounds", ""))
        if not bounds:
            continue
        x1, y1, x2, y2 = bounds
        width = x2 - x1
        height = y2 - y1
        if width <= 0 or height <= 0:
            continue
        center = ((x1 + x2) // 2, (y1 + y2) // 2)
        if not _point_in_bounds(center, container_bounds):
            continue
        if center[1] < lower_half_start:
            continue

        raw_text = f"{node.attrib.get('text', '')} {node.attrib.get('content-desc', '')}"
        text = re.sub(r"\s+", " ", raw_text.strip().lower())
        if text and any(n in text for n in COOKIE_NEGATIVES):
            continue

        clickable = node.attrib.get("clickable", "false") == "true"
        klass = node.attrib.get("class", "").lower()
        has_button_class = "button" in klass
        button_like_geometry = _looks_like_button_geometry(width, height, screen_w, screen_h)
        if not (clickable or has_button_class or button_like_geometry):
            continue

        # Avoid full-width body blocks; keep fallback conservative.
        if width > int(c_width * 0.95) and height > int(c_height * 0.45):
            continue

        matched_positives = [p for p in COOKIE_POSITIVES if p in text] if text else []
        tap_x, tap_y = _cookie_tap_point_from_bounds(bounds, prefer_lower=(clickable or has_button_class))
        if not _point_in_bounds((tap_x, tap_y), container_bounds):
            continue

        score = 0
        if clickable:
            score += 4
        if has_button_class:
            score += 4
        if button_like_geometry:
            score += 2
        if center[1] > cy1 + int(c_height * 0.70):
            score += 4
        elif center[1] > cy1 + int(c_height * 0.58):
            score += 2

        if any(t in matched_positives for t in COOKIE_STRONG_LABELS):
            score += 6
        elif any(t in matched_positives for t in COOKIE_WEAK_LABELS):
            score += 3
        elif matched_positives:
            score += 1

        if text:
            if len(text) <= 30:
                score += 2
            elif len(text) > 55:
                score -= 2
        else:
            score += 1

        found.append(
            {
                "score": score,
                "text": text or "<container-fallback-no-text>",
                "center": (tap_x, tap_y),
                "clickable": clickable,
                "used_clickable_ancestor": False,
                "target_class": klass,
                "target_bounds": bounds,
                "in_container": True,
                "fallback": True,
            }
        )

    # Last-resort point strictly inside lower container area.
    if not found and container.get("score", 0) >= 6 and c_height >= int(screen_h * 0.10):
        tap_x, tap_y = _cookie_tap_point_from_bounds(container_bounds, prefer_lower=True)
        if _point_in_bounds((tap_x, tap_y), container_bounds):
            found.append(
                {
                    "score": -1,
                    "text": "<container-lower-fallback>",
                    "center": (tap_x, tap_y),
                    "clickable": False,
                    "used_clickable_ancestor": False,
                    "target_class": "",
                    "target_bounds": container_bounds,
                    "in_container": True,
                    "fallback": True,
                }
            )

    found.sort(key=lambda item: (-item["score"], -item["center"][1]))
    if found:
        print("Top in-container fallback cookie candidates:")
        for idx, candidate in enumerate(found[:3], start=1):
            print(
                f"  {idx}) score={candidate['score']} bounds={candidate['target_bounds']} "
                f"text='{candidate['text'][:80]}'"
            )
    if logger and found:
        for idx, candidate in enumerate(found[:3], start=1):
            logger.info(
                "Cookie fallback candidate #%s score=%s bounds=%s text=%s",
                idx,
                candidate["score"],
                candidate["target_bounds"],
                candidate["text"][:120],
            )
    return found


def _find_visual_cookie_fallback(xml: str, logger=None, host: Optional[str] = None) -> Optional[dict]:
    try:
        tree = ET.fromstring(xml)
    except Exception:
        return None

    nodes = list(tree.iter())
    if not nodes:
        return None
    screen_w, screen_h = _infer_screen_size(nodes)

    candidates: list[dict] = []
    for node in nodes:
        bounds = _parse_bounds(node.attrib.get("bounds", ""))
        if not bounds:
            continue
        x1, y1, x2, y2 = bounds
        width = x2 - x1
        height = y2 - y1
        if width <= 0 or height <= 0:
            continue

        # Ignore tiny controls and near-fullscreen backgrounds.
        if width < int(screen_w * 0.45) or height < int(screen_h * 0.10):
            continue
        if width > int(screen_w * 0.99) and height > int(screen_h * 0.82):
            continue

        # Focus on lower modal/banner style regions.
        if y1 < int(screen_h * 0.45):
            continue
        if y2 < int(screen_h * 0.70):
            continue
        if height > int(screen_h * 0.50):
            continue

        klass = node.attrib.get("class", "").lower()
        score = 0
        if width >= int(screen_w * 0.72):
            score += 4
        elif width >= int(screen_w * 0.58):
            score += 2

        if height >= int(screen_h * 0.13):
            score += 3
        if y2 >= int(screen_h * 0.88):
            score += 4
        elif y2 >= int(screen_h * 0.80):
            score += 2

        if any(k in klass for k in ("dialog", "sheet", "layout", "frame", "group", "container", "modal")):
            score += 2

        candidates.append(
            {
                "score": score,
                "bounds": bounds,
                "class_name": klass,
            }
        )

    if not candidates:
        return None

    candidates.sort(key=lambda item: (-item["score"], -_bounds_area(item["bounds"])))
    best = candidates[0]
    if best["score"] < 7:
        return None

    tap_ratio = 0.68
    preset = _cookie_domain_visual_preset(host)
    if preset:
        tap_ratio = preset.get("tap_ratio_y", tap_ratio)

    x1, y1, x2, y2 = best["bounds"]
    width = x2 - x1
    height = y2 - y1
    tap_x = x1 + (width // 2)
    tap_y = y1 + int(height * tap_ratio)
    tap_x, tap_y = _clamp_point_to_bounds((tap_x, tap_y), best["bounds"])

    return {
        "score": best["score"],
        "text": "<visual_cookie_fallback>",
        "center": (tap_x, tap_y),
        "clickable": False,
        "used_clickable_ancestor": False,
        "target_class": best["class_name"],
        "target_bounds": best["bounds"],
        "in_container": True,
        "fallback": True,
    }


def _extract_current_host(xml: str) -> Optional[str]:
    lower_xml = (xml or "").lower()
    for token in ("coindesk", "investopedia", "nike"):
        if token in lower_xml:
            return token

    try:
        tree = ET.fromstring(xml)
    except Exception:
        return None

    domain_re = re.compile(r"(?:https?://)?(?:www\.)?([a-z0-9-]+(?:\.[a-z0-9-]+)+)")
    for node in tree.iter():
        raw_text = f"{node.attrib.get('text', '')} {node.attrib.get('content-desc', '')}".lower()
        if not raw_text.strip():
            continue
        match = domain_re.search(raw_text)
        if not match:
            continue
        host = match.group(1).strip(".")
        if host:
            return host
    return None


def _cookie_domain_visual_preset(host: Optional[str]) -> Optional[dict]:
    h = (host or "").lower()
    if not h:
        return None
    if "coindesk" in h:
        return {"tap_ratio_y": 0.72}
    if "investopedia" in h:
        return {"tap_ratio_y": 0.70}
    if "nike" in h:
        return {"tap_ratio_y": 0.74}
    return None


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


def _find_large_ancestor_bounds(
    node: ET.Element,
    parent_map: dict[ET.Element, ET.Element],
    screen_w: int,
    screen_h: int,
) -> Optional[tuple[int, int, int, int]]:
    current: Optional[ET.Element] = node
    best: Optional[tuple[int, int, int, int]] = None
    best_area = 0
    depth = 0
    while current is not None and depth <= 8:
        bounds = _parse_bounds(current.attrib.get("bounds", ""))
        if bounds:
            x1, y1, x2, y2 = bounds
            width = x2 - x1
            height = y2 - y1
            area = width * height
            if width > 0 and height > 0:
                if width >= int(screen_w * 0.40) and height >= int(screen_h * 0.06):
                    if area > best_area:
                        best = bounds
                        best_area = area
        current = parent_map.get(current)
        depth += 1
    return best


def _bounds_area(bounds: tuple[int, int, int, int]) -> int:
    x1, y1, x2, y2 = bounds
    return max(0, x2 - x1) * max(0, y2 - y1)


def _bounds_overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int], margin: int = 0) -> bool:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    return not (
        ax2 < (bx1 - margin)
        or ax1 > (bx2 + margin)
        or ay2 < (by1 - margin)
        or ay1 > (by2 + margin)
    )


def _point_in_bounds(point: tuple[int, int], bounds: tuple[int, int, int, int]) -> bool:
    x, y = point
    x1, y1, x2, y2 = bounds
    return x1 <= x <= x2 and y1 <= y <= y2


def _clamp_point_to_bounds(point: tuple[int, int], bounds: tuple[int, int, int, int]) -> tuple[int, int]:
    x, y = point
    x1, y1, x2, y2 = bounds
    width = x2 - x1
    height = y2 - y1
    min_x = x1 + 1 if width > 2 else x1
    max_x = x2 - 1 if width > 2 else x2
    min_y = y1 + 1 if height > 2 else y1
    max_y = y2 - 1 if height > 2 else y2
    return max(min_x, min(max_x, x)), max(min_y, min(max_y, y))


def _looks_like_button_geometry(width: int, height: int, screen_w: int, screen_h: int) -> bool:
    if width <= 0 or height <= 0:
        return False

    min_w = int(screen_w * 0.10)
    max_w = int(screen_w * 0.96)
    min_h = 34
    max_h = int(screen_h * 0.16)
    return min_w <= width <= max_w and min_h <= height <= max_h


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
