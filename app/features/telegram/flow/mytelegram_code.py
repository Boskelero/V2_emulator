from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET
from typing import Optional, Tuple
from app.features.fivesim.storage import load_current_account_record, update_account_record

from app.adb.client import ADBClient
from app.features.telegram.config import load_telegram_config
from app.features.telegram.installer import launch_telegram


def fetch_login_code_from_telegram(
    *,
    adb: ADBClient,
    serial: str | None,
    phone_key: str | None = None,
    logger=None,
    backend=None,
    instance_name: str | None = None,
    package: str | None = None,
) -> Tuple[bool, Optional[str], Optional[str]]:
    """
    Open Telegram, detect code-related UI nodes from XML, extract the web login code,
    return to the existing my.telegram page, and paste the code.
    Returns (ok, code, reason).
    """
    if not serial:
        return False, None, "no_serial"

    resolved_pkg = package
    if not resolved_pkg:
        cfg_pkg = None
        try:
            cfg_pkg = load_telegram_config().package
        except Exception:
            cfg_pkg = None
        resolved_pkg = cfg_pkg or "org.telegram.messenger"

    if logger:
        logger.info("mytelegram: ensure telegram foreground (pkg=%s)", resolved_pkg)
        logger.info("mytelegram_code_phase_started")
    if not _ensure_telegram_foreground(
        adb=adb,
        serial=serial,
        logger=logger,
        backend=backend,
        instance_name=instance_name,
        package=resolved_pkg,
    ):
        if logger:
            logger.info("mytelegram: telegram foreground failed")
        return False, None, "telegram_launch_failed"

    _dismiss_common_popups(adb=adb, serial=serial, logger=logger)

    if logger:
        logger.info("mytelegram: begin UI-based code extraction retries")
    code_ok = False
    code = None
    last_reason: Optional[str] = None
    for attempt in range(1, 6):
        code_ok, code = _tap_and_extract_code(adb=adb, serial=serial, logger=logger)
        if code_ok and code:
            break
        last_reason = code
        if logger:
            logger.info("mytelegram: code attempt %s failed (%s); retrying after delay", attempt, code or "none")
        time.sleep(1.4)
    if not code_ok or not code:
        return False, None, last_reason or "code_not_found"
    if logger:
        logger.info("mytelegram: code extracted %s", code)

    if not _save_mytelegram_code(phone_key, code, logger):
        if logger:
            logger.info("mytelegram: save code failed")
        return False, None, "mytelegram_code_save_failed"

    if logger:
        logger.info("mytelegram: returning to browser")
        logger.info("mytelegram_return_to_browser")
    if not _return_to_existing_mytelegram(adb=adb, serial=serial, logger=logger):
        if logger:
            logger.info("mytelegram: browser_return_failed")
        return False, None, "browser_return_failed"

    if logger:
        logger.info("mytelegram: pasting code into browser")
        logger.info("mytelegram_paste_code")
    if not _paste_code_into_mytelegram(adb=adb, serial=serial, code=code, logger=logger):
        if logger:
            logger.info("mytelegram: paste_back_failed")
        return False, None, "paste_back_failed"

    if logger:
        logger.info("mytelegram: login flow completed")
    return True, code, None


def _tap_and_extract_code(*, adb: ADBClient, serial: str, logger=None) -> Tuple[bool, Optional[str]]:
    """
    UI-based code fetch:
      1) dump XML
      2) find code/login/telegram/5-8 digit candidate node
      3) tap candidate bounds center
      4) dump again and extract code
    """
    try:
        xml = _dump_telegram_ui(adb=adb, serial=serial, filename="tg_chat_scan.xml")
    except Exception as exc:
        if logger:
            logger.debug("code scan dump failed: %s", exc)
        return False, "code_scan_dump_failed"

    candidate, diagnostics = _find_code_node_candidate(xml, logger=logger)
    if logger:
        logger.info(
            "mytelegram: code-node scan matched=%s code_matches=%s digit_matches=%s",
            diagnostics.get("matched_count", 0),
            diagnostics.get("code_keyword_count", 0),
            diagnostics.get("digit_match_count", 0),
        )
        logger.info(
            "mytelegram_ui_scan matched_count=%s digit_match_count=%s",
            diagnostics.get("matched_count", 0),
            diagnostics.get("digit_match_count", 0),
        )

    if not candidate:
        # If no tap candidate exists yet, still attempt direct extraction from current dump.
        code_direct = _extract_code_from_xml(xml, logger)
        if code_direct and _is_valid_code(code_direct):
            if logger:
                logger.info("mytelegram: extracted code from current dump without tap: %s", code_direct)
            return True, code_direct
        return False, "code_node_not_found"

    bounds = candidate["bounds"]
    tap_x, tap_y = _center_of_bounds(bounds)
    if logger:
        logger.info(
            "mytelegram: selected candidate text=%s score=%s bounds=%s tap=%s,%s",
            candidate.get("text_log"),
            candidate.get("score"),
            bounds,
            tap_x,
            tap_y,
        )
        logger.info(
            "mytelegram_selected_candidate text=%s bounds=%s score=%s",
            candidate.get("text_log"),
            bounds,
            candidate.get("score"),
        )

    try:
        adb.shell(f"input tap {tap_x} {tap_y}", device=serial)
        time.sleep(1.0)
        xml_after = _dump_telegram_ui(adb=adb, serial=serial, filename="tg_chat_after_tap.xml")
    except Exception as exc:
        if logger:
            logger.debug("candidate tap/dump failed: %s", exc)
        return False, "code_candidate_tap_failed"

    code = _extract_code_from_xml(xml_after, logger)
    if not code:
        code = _extract_code_from_text(candidate.get("text", ""))
    if logger:
        logger.info("mytelegram: extracted code value=%s", code or "none")
        logger.info("mytelegram_extracted_code=%s", code or "none")
    if not code:
        return False, "mytelegram_code_extract_failed"
    if not _is_valid_code(code):
        if logger:
            logger.warning("mytelegram_code_invalid: %s", code)
        return False, "mytelegram_code_invalid"
    return True, code


def _dump_telegram_ui(*, adb: ADBClient, serial: str, filename: str) -> str:
    remote_path = f"/sdcard/{filename}"
    adb.shell(f"uiautomator dump {remote_path}", device=serial)
    return adb.shell(f"cat {remote_path}", device=serial) or ""


def _find_code_node_candidate(xml: str, logger=None) -> tuple[Optional[dict], dict]:
    nodes = _parse_ui_nodes(xml)
    if not nodes:
        return None, {"matched_count": 0, "code_keyword_count": 0, "digit_match_count": 0}

    screen_w = max((n["bounds"][2] for n in nodes if n["bounds"]), default=0)
    screen_h = max((n["bounds"][3] for n in nodes if n["bounds"]), default=0)

    matched_count = 0
    code_keyword_count = 0
    digit_match_count = 0
    candidates: list[dict] = []

    for node in nodes:
        text = node["text"]
        if not text:
            continue
        low = text.lower()
        has_code_kw = "code" in low
        has_login_kw = "login" in low
        has_telegram_kw = "telegram" in low
        has_digit_code = re.search(r"\b\d{5,8}\b", text) is not None
        has_signal = has_code_kw or has_login_kw or has_telegram_kw or has_digit_code
        if not has_signal:
            continue

        matched_count += 1
        if has_code_kw:
            code_keyword_count += 1
        if has_digit_code:
            digit_match_count += 1

        bounds = node["bounds"]
        if not bounds:
            continue
        x1, y1, x2, y2 = bounds
        width = x2 - x1
        height = y2 - y1
        if width <= 0 or height <= 0:
            continue
        if width < 80 or height < 18:
            continue

        # Ignore giant background/surface containers.
        if screen_w and screen_h and width >= int(screen_w * 0.95) and height >= int(screen_h * 0.80):
            continue

        center_y = y1 + (height // 2)
        score = 0
        if has_digit_code:
            score += 120
        if has_code_kw:
            score += 60
        if has_login_kw:
            score += 30
        if has_telegram_kw:
            score += 20
        if "my.telegram" in low or "my telegram" in low:
            score += 40
        if node["clickable"]:
            score += 16
        if "button" in node["class_name"]:
            score += 10
        if screen_h and center_y < int(screen_h * 0.18):
            score -= 35
        if screen_h and center_y > int(screen_h * 0.45):
            score += 8
        if len(text) <= 90:
            score += 4
        else:
            score -= 6

        candidates.append(
            {
                "text": text,
                "text_log": _short_text(text),
                "bounds": bounds,
                "score": score,
                "clickable": node["clickable"],
            }
        )

    if not candidates:
        return None, {
            "matched_count": matched_count,
            "code_keyword_count": code_keyword_count,
            "digit_match_count": digit_match_count,
        }

    candidates.sort(key=lambda c: c["score"], reverse=True)
    if logger:
        top = candidates[:3]
        for idx, cand in enumerate(top, start=1):
            logger.info(
                "mytelegram: candidate[%s] score=%s clickable=%s bounds=%s text=%s",
                idx,
                cand["score"],
                cand["clickable"],
                cand["bounds"],
                cand["text_log"],
            )
    return candidates[0], {
        "matched_count": matched_count,
        "code_keyword_count": code_keyword_count,
        "digit_match_count": digit_match_count,
    }


def _parse_ui_nodes(xml: str) -> list[dict]:
    try:
        root = ET.fromstring(xml)
    except Exception:
        return []

    nodes: list[dict] = []
    for el in root.iter("node"):
        text = (el.attrib.get("text") or "").strip()
        desc = (el.attrib.get("content-desc") or "").strip()
        merged_text = " ".join([p for p in (text, desc) if p]).strip()
        bounds = _parse_bounds(el.attrib.get("bounds") or "")
        if not merged_text and not bounds:
            continue
        nodes.append(
            {
                "text": merged_text,
                "bounds": bounds,
                "clickable": (el.attrib.get("clickable") or "").lower() == "true",
                "class_name": (el.attrib.get("class") or "").lower(),
            }
        )
    return nodes


def _parse_bounds(raw: str) -> Optional[tuple[int, int, int, int]]:
    m = re.search(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", raw)
    if not m:
        return None
    x1, y1, x2, y2 = map(int, m.groups())
    if x2 <= x1 or y2 <= y1:
        return None
    return x1, y1, x2, y2


def _center_of_bounds(bounds: tuple[int, int, int, int]) -> tuple[int, int]:
    x1, y1, x2, y2 = bounds
    return x1 + ((x2 - x1) // 2), y1 + ((y2 - y1) // 2)


def _extract_code_from_text(text: str) -> Optional[str]:
    if not text:
        return None
    tokens = re.findall(r"\b([A-Za-z0-9]{4,32})\b", text)
    filtered = [token for token in tokens if _is_valid_code(token)]
    return _select_best_candidate(filtered)


def _short_text(text: str, max_len: int = 100) -> str:
    compact = " ".join(text.split())
    if len(compact) <= max_len:
        return compact
    return compact[: max_len - 3] + "..."


def _dismiss_common_popups(*, adb: ADBClient, serial: str, logger=None) -> None:
    """
    Best-effort taps to clear small permission dialogs that sometimes appear on launch.
    Kept here so launch stays clean; runs once before chat navigation.
    """
    try:
        # Allow contacts / small dialogs (coordinates tuned for LDPlayer)
        for tap in ("850 1435", "800 1165", "800 1165"):
            adb.shell(f"input tap {tap}", device=serial)
            time.sleep(0.4)
        if logger:
            logger.info("telegram popups cleared (best-effort)")
    except Exception as exc:
        if logger:
            logger.debug("popup clear failed: %s", exc)


def _extract_code_from_xml(xml: str, logger=None) -> Optional[str]:
    """
    Extract my.telegram confirmation code from chat XML.
    Valid codes:
      - 5-8 digit numeric (common Telegram pattern)
      - 6-16 alphanumeric containing at least one digit and one letter
    Reject generic words (notifications, message, telegram, code, confirmation, login).
    """
    lines = xml.splitlines()
    code_lines = [ln for ln in lines if any(k in ln.lower() for k in ("code", "telegram"))]
    candidates: list[str] = []
    token_re = re.compile(r"\b([A-Za-z0-9]{4,32})\b")
    for ln in code_lines:
        for m in token_re.findall(ln):
            candidates.append(m)
    filtered = [c for c in candidates if _is_valid_code(c)]
    if logger:
        logger.info("my.telegram code candidates found: %d filtered: %d", len(candidates), len(filtered))
    best = _select_best_candidate(filtered)
    if best and logger:
        logger.info("my.telegram selected code candidate: %s", best)
    return best


def _select_best_candidate(candidates: list[str]) -> Optional[str]:
    """
    Heuristic selector for confirmation code:
    - prefer 5-8 digit numeric codes (common Telegram pattern)
    - then 6-12 alphanumeric containing both letters and digits
    - else longest candidate
    """
    if not candidates:
        return None

    numeric = [c for c in candidates if c.isdigit() and 5 <= len(c) <= 8]
    if numeric:
        return numeric[0]

    alnum = [c for c in candidates if 6 <= len(c) <= 12 and any(ch.isdigit() for ch in c) and any(ch.isalpha() for ch in c)]
    if alnum:
        return alnum[0]

    return max(candidates, key=len)


def _return_to_existing_mytelegram(*, adb: ADBClient, serial: str, logger=None) -> bool:
    """
    Bring the existing my.telegram browser task to foreground without opening a new tab.
    """
    try:
        adb.shell("input keyevent 187", device=serial)  # APP_SWITCH
        time.sleep(0.5)
        adb.shell("input tap 200 400", device=serial)  # select previous task card
        time.sleep(1.0)
        return True
    except Exception as exc:
        if logger:
            logger.debug("return to my.telegram failed: %s", exc)
        return False


def _paste_code_into_mytelegram(*, adb: ADBClient, serial: str, code: str, logger=None) -> bool:
    """
    Focus the existing confirmation code field in my.telegram and type the code.
    """
    try:
        adb.shell("input tap 540 780", device=serial)  # code field area
        time.sleep(0.3)
        for _ in range(10):
            adb.shell("input keyevent 67", device=serial)
        adb.shell(f"input text {code}", device=serial)
        time.sleep(0.5)

        # Tap Sign In
        adb.shell("input tap 200 1850", device=serial)
        time.sleep(1.5)
        return True
    except Exception as exc:
        if logger:
            logger.debug("paste code into my.telegram failed: %s", exc)
        return False


def _ensure_telegram_foreground(*, adb: ADBClient, serial: str, logger=None, backend=None, instance_name: str | None = None, package: str | None = None) -> bool:
    cfg = load_telegram_config()
    pkg = package or cfg.package or "org.telegram.messenger"
    launcher_activity = cfg.launcher_activity or f"{pkg}/.DefaultIcon"

    try:
        # Try focused activity check first
        adb.shell("uiautomator dump /sdcard/tg_focus.xml", device=serial)
        xml = adb.shell("cat /sdcard/tg_focus.xml", device=serial) or ""
        if pkg in xml:
            return True
    except Exception:
        pass

    # Explicitly launch Telegram
    try:
        if backend and instance_name:
            try:
                launch_telegram(
                    backend=backend,
                    instance_name=instance_name,
                    config=cfg,
                    serial=serial,
                    logger=logger,
                    package_override=pkg,
                )
            except Exception as exc:
                if logger:
                    logger.debug("telegram launch via backend failed: %s", exc)
        else:
            # adb direct launch
            adb.shell(f"am start -n {launcher_activity}", device=serial)
    except Exception as exc:
        if logger:
            logger.debug("telegram launch failed: %s", exc)
        # fallback monkey
        try:
            adb.shell(f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1", device=serial)
        except Exception:
            pass

    time.sleep(2.0)
    try:
        adb.shell("uiautomator dump /sdcard/tg_focus2.xml", device=serial)
        xml2 = adb.shell("cat /sdcard/tg_focus2.xml", device=serial) or ""
        if pkg in xml2:
            return True
    except Exception:
        pass
    return False


def _save_mytelegram_code(phone_key: str | None, code: str, logger=None) -> bool:
    if not phone_key:
        return False
    if not _is_valid_code(code):
        if logger:
            logger.warning("refusing to save invalid my.telegram code: %s", code)
        return False
    try:
        current = load_current_account_record() or {}
        mt = current.get("my_telegram", {}) if current else {}
        mt.update(
            {
                "confirmation_code": code,
                "confirmation_code_received": True,
                "confirmation_code_received_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
        )
        update_account_record(phone_key, {"my_telegram": mt})
        # verify saved value
        verify = load_current_account_record() or {}
        saved = (verify.get("my_telegram") or {}).get("confirmation_code")
        if saved != code:
            if logger:
                logger.warning("mytelegram_code_mismatch: extracted=%s saved=%s", code, saved)
            return False
        if logger:
            logger.info("mytelegram confirmation code saved")
        return True
    except Exception as exc:
        if logger:
            logger.debug("mytelegram code save failed: %s", exc)
        return False


def _is_valid_code(code: str) -> bool:
    if not code or len(code) < 4:
        return False
    code_low = code.lower()
    blacklist = {"notifications", "notification", "message", "messages", "telegram", "code", "confirmation", "login"}
    if code_low in blacklist:
        return False
    if not re.fullmatch(r"[A-Za-z0-9]+", code):
        return False
    if code.isdigit():
        return 5 <= len(code) <= 8
    if code.isalpha():
        return False
    # mixed alphanumeric
    return 6 <= len(code) <= 16 and any(ch.isdigit() for ch in code) and any(ch.isalpha() for ch in code)


