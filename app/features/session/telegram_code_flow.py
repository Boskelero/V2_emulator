from __future__ import annotations

import re
import time
import html
from typing import Optional

from app.features.telegram.config import load_telegram_config
from app.features.telegram.flow.mytelegram_code import _ensure_telegram_foreground

CHAT_TAP_XY = (550, 520)
MESSAGE_LONG_PRESS_XY = (550, 1300)
COPY_CODE_TAP_XY = (675, 155)
LONG_PRESS_DURATION_MS = 800
WAIT_BEFORE_INTERACTION_SECONDS = 6.5
WAIT_AFTER_CHAT_TAP_SECONDS = 1.2
WAIT_AFTER_LONG_PRESS_SECONDS = 1.0
WAIT_AFTER_COPY_TAP_SECONDS = 0.8
CHAT_MATCH_TERMS = ("telegram", "login code", "confirmation code")


def fetch_telegram_login_code(
    *,
    adb,
    serial: str | None,
    backend=None,
    logger=None,
) -> tuple[Optional[str], Optional[str]]:
    if not serial:
        return None, "no_serial"

    package = load_telegram_config().package
    ok_fg = _ensure_telegram_foreground(
        adb=adb,
        serial=serial,
        logger=logger,
        backend=backend,
        instance_name=None,
        package=package,
    )
    if not ok_fg:
        return None, "telegram_not_foreground"

    if logger:
        logger.info("session_code_flow_wait_before_interaction=%.1fs", WAIT_BEFORE_INTERACTION_SECONDS)
    time.sleep(WAIT_BEFORE_INTERACTION_SECONDS)

    for attempt in (1, 2):
        if logger:
            logger.info("session_code_flow_open_chat attempt=%s", attempt)
        _open_telegram_service_chat(adb=adb, serial=serial, logger=logger)
        if logger:
            logger.info("session_code_flow_chat_opened_wait=%.1fs", WAIT_AFTER_CHAT_TAP_SECONDS)
        time.sleep(WAIT_AFTER_CHAT_TAP_SECONDS)

        ui_code = _extract_code_from_current_chat_ui(adb=adb, serial=serial, logger=logger)
        if ui_code:
            if logger:
                logger.info("session_code_flow_extracted_code source=ui_dump code=%s", ui_code)
            return ui_code, None

        if logger:
            logger.info("session_code_flow_long_press attempt=%s", attempt)
        _long_press_code_message(adb=adb, serial=serial, logger=logger)
        time.sleep(WAIT_AFTER_LONG_PRESS_SECONDS)

        _tap_copy_button(adb=adb, serial=serial, logger=logger)
        time.sleep(WAIT_AFTER_COPY_TAP_SECONDS)

        clipboard_text = _read_clipboard_text(adb=adb, serial=serial, logger=logger)
        if not clipboard_text:
            if attempt == 1:
                if logger:
                    logger.info("session_code_flow_clipboard_empty_retrying")
                time.sleep(0.8)
                continue
            _capture_ui_debug_dump(adb=adb, serial=serial, logger=logger, tag="clipboard_empty")
            return None, "clipboard_empty"

        code = _extract_confirmation_code(clipboard_text)
        if not code:
            if logger:
                logger.info(
                    "session_code_flow_clipboard_no_code preview=%s",
                    _preview(clipboard_text),
                )
            _capture_ui_debug_dump(adb=adb, serial=serial, logger=logger, tag="code_not_found")
            return None, "session_code_not_found"

        if logger:
            logger.info("session_code_flow_extracted_code=%s", code)
        return code, None

    return None, "session_code_not_found"


def fetch_confirmation_code_from_telegram_clipboard(
    *,
    adb,
    serial: str | None,
    backend=None,
    logger=None,
) -> tuple[Optional[str], Optional[str]]:
    # Backward-compatible alias for callers that still use old name.
    return fetch_telegram_login_code(
        adb=adb,
        serial=serial,
        backend=backend,
        logger=logger,
    )


def _long_press_code_message(*, adb, serial: str, logger=None) -> None:
    x, y = MESSAGE_LONG_PRESS_XY
    adb.shell(f"input swipe {x} {y} {x} {y} {LONG_PRESS_DURATION_MS}", device=serial)
    if logger:
        logger.info(
            "session_code_flow_message_long_press x=%s y=%s duration_ms=%s",
            x,
            y,
            LONG_PRESS_DURATION_MS,
        )


def _open_telegram_service_chat(*, adb, serial: str, logger=None) -> None:
    ui_xml = _dump_ui_xml(adb=adb, serial=serial, logger=logger, tag="chat_picker")
    candidate = _find_telegram_chat_candidate(ui_xml)
    if candidate:
        bounds_raw, center_x, center_y = candidate
        adb.shell(f"input tap {center_x} {center_y}", device=serial)
        if logger:
            logger.info("telegram_chat_detected bounds=%s", bounds_raw)
            logger.info("session_code_flow_open_chat_tap x=%s y=%s", center_x, center_y)
        return

    if logger:
        logger.warning("fallback_chat_tap_used")
    x, y = CHAT_TAP_XY
    adb.shell(f"input tap {x} {y}", device=serial)
    if logger:
        logger.info("session_code_flow_open_chat_tap x=%s y=%s", x, y)


def _dump_ui_xml(*, adb, serial: str, logger=None, tag: str) -> str:
    remote_path = f"/sdcard/session_code_flow_{tag}_{int(time.time())}.xml"
    try:
        adb.shell(f"uiautomator dump {remote_path}", device=serial)
        return adb.shell(f"cat {remote_path}", device=serial) or ""
    except Exception as exc:
        if logger:
            logger.debug("session_code_flow_ui_dump_failed tag=%s error=%s", tag, exc)
        return ""


def _find_telegram_chat_candidate(xml: str) -> tuple[str, int, int] | None:
    if not xml:
        return None
    nodes = re.findall(r"<node\b[^>]*>", xml)
    best: tuple[int, int, str, int, int] | None = None
    # tuple payload: (score, area, bounds_raw, center_x, center_y)

    for node in nodes:
        bounds_raw = _extract_node_attr(node, "bounds")
        bounds = _parse_bounds(bounds_raw)
        if not bounds:
            continue

        text = html.unescape(_extract_node_attr(node, "text"))
        content_desc = html.unescape(_extract_node_attr(node, "content-desc"))
        payload = " ".join(part for part in (text, content_desc) if part).strip()
        payload_low = payload.lower()
        if not payload_low:
            continue

        score = 0
        if "telegram" in payload_low:
            score += 100
            if payload_low.strip() == "telegram":
                score += 40
        if "service notifications" in payload_low:
            score += 90
        if "login code" in payload_low:
            score += 70
        if "confirmation code" in payload_low:
            score += 70
        if re.search(r"\b\d{5,8}\b", payload_low):
            score += 60
        if not any(term in payload_low for term in CHAT_MATCH_TERMS):
            continue
        if score <= 0:
            continue

        x1, y1, x2, y2 = bounds
        area = max(0, (x2 - x1)) * max(0, (y2 - y1))
        center_x = (x1 + x2) // 2
        center_y = (y1 + y2) // 2
        candidate = (score, area, bounds_raw, center_x, center_y)
        if best is None or (candidate[0], candidate[1]) > (best[0], best[1]):
            best = candidate

    if not best:
        return None
    return best[2], best[3], best[4]


def _extract_node_attr(node: str, attr: str) -> str:
    m = re.search(rf'{re.escape(attr)}="([^"]*)"', node)
    return m.group(1) if m else ""


def _parse_bounds(bounds_raw: str) -> tuple[int, int, int, int] | None:
    if not bounds_raw:
        return None
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds_raw)
    if not m:
        return None
    try:
        x1, y1, x2, y2 = (int(m.group(i)) for i in range(1, 5))
    except Exception:
        return None
    if x2 <= x1 or y2 <= y1:
        return None
    return x1, y1, x2, y2


def _tap_copy_button(*, adb, serial: str, logger=None) -> None:
    x, y = COPY_CODE_TAP_XY
    adb.shell(f"input tap {x} {y}", device=serial)
    if logger:
        logger.info("session_code_flow_copy_tap x=%s y=%s", x, y)


def _capture_ui_debug_dump(*, adb, serial: str, logger=None, tag: str) -> None:
    remote_path = f"/sdcard/session_code_flow_{tag}_{int(time.time())}.xml"
    try:
        adb.shell(f"uiautomator dump {remote_path}", device=serial)
        if logger:
            logger.info("session_code_flow_ui_dump tag=%s path=%s", tag, remote_path)
    except Exception as exc:
        if logger:
            logger.debug("session_code_flow_ui_dump_failed tag=%s error=%s", tag, exc)


def _extract_code_from_current_chat_ui(*, adb, serial: str, logger=None) -> Optional[str]:
    remote_path = f"/sdcard/session_code_flow_chat_{int(time.time())}.xml"
    try:
        adb.shell(f"uiautomator dump {remote_path}", device=serial)
        time.sleep(0.3)
        xml = adb.shell(f"cat {remote_path}", device=serial) or ""
    except Exception as exc:
        if logger:
            logger.debug("session_code_flow_ui_extract_dump_failed error=%s", exc)
        return None

    candidates = _extract_visible_text_candidates(xml)
    if logger:
        logger.info(
            "session_code_flow_ui_text_candidates count=%s preview=%s",
            len(candidates),
            _preview(" | ".join(candidates[:5])),
        )

    login_codes: list[str] = []
    fallback_codes: list[str] = []
    all_codes: list[str] = []

    for value in candidates:
        login_match = re.search(r"login code:\s*(\d{5})", value, flags=re.IGNORECASE)
        if login_match:
            code = login_match.group(1)
            login_codes.append(code)
            all_codes.append(code)
            continue

        fallback_match = re.search(r"\b(\d{5})\b", value)
        if fallback_match:
            code = fallback_match.group(1)
            fallback_codes.append(code)
            all_codes.append(code)

    selected = login_codes[-1] if login_codes else (fallback_codes[-1] if fallback_codes else None)
    if logger and all_codes:
        logger.info("session_code_flow_ui_codes_found=%s", ",".join(all_codes))
    if logger and selected:
        logger.info("session_code_flow_ui_code_selected=%s", selected)
    return selected


def _extract_visible_text_candidates(xml: str) -> list[str]:
    if not xml:
        return []
    values: list[str] = []
    patterns = [
        r'text="([^"]*)"',
        r'content-desc="([^"]*)"',
    ]
    for pattern in patterns:
        for match in re.findall(pattern, xml):
            text = html.unescape(match or "").strip()
            if text:
                values.append(text)
    return values


def _read_clipboard_text(*, adb, serial: str, logger=None) -> Optional[str]:
    commands = [
        "am broadcast -a clipper.get",
        "cmd clipboard get",
        "cmd clipboard get primary",
        "cmd clipboard get --user 0",
        "cmd clipboard get primary --user 0",
    ]

    for command in commands:
        try:
            raw = (adb.shell(command, device=serial) or "").strip()
        except Exception:
            raw = ""
        if logger:
            logger.info(
                "session_code_flow_clipboard_raw command=%s preview=%s",
                command,
                _preview(raw),
            )
        text = _normalize_clipboard_output(raw)
        if logger:
            logger.info(
                "session_code_flow_clipboard_normalized command=%s preview=%s",
                command,
                _preview(text or ""),
            )
        if text:
            if logger:
                logger.info("session_code_flow_clipboard_source=%s", command)
            return text

    try:
        dumpsys = adb.shell("dumpsys clipboard", device=serial) or ""
    except Exception:
        dumpsys = ""
    if logger:
        logger.info(
            "session_code_flow_clipboard_raw command=%s preview=%s",
            "dumpsys clipboard",
            _preview(dumpsys),
        )
    text = _parse_clipboard_from_dumpsys(dumpsys)
    if logger:
        logger.info(
            "session_code_flow_clipboard_normalized command=%s preview=%s",
            "dumpsys clipboard",
            _preview(text or ""),
        )
    if text and logger:
        logger.info("session_code_flow_clipboard_source=dumpsys")
    return text


def _normalize_clipboard_output(raw: str) -> Optional[str]:
    if not raw:
        return None
    text = raw.strip()
    if not text:
        return None
    low = text.lower()
    if (
        "no primary clip" in low
        or low == "null"
        or "unknown command" in low
        or "exception" in low
        or "permission denial" in low
    ):
        return None

    # Try explicit payload extraction first (works for some broadcast wrappers).
    m = re.search(r'data="([^"\n\r]{1,200})"', text, flags=re.IGNORECASE)
    if m:
        payload = _cleanup_clipboard_candidate(m.group(1))
        if payload:
            return payload

    m = re.search(r'\bdata=([^\n\r]{1,200})', text, flags=re.IGNORECASE)
    if m:
        payload = _cleanup_clipboard_candidate(m.group(1))
        if payload:
            return payload

    # Reject generic broadcast wrapper output when no real payload is present.
    if (
        "broadcast completed" in low
        or "broadcasting:" in low
        or "result=" in low
        or "intent {" in low
        or "clipper.get" in low
    ):
        return None

    m = re.search(r'"([^"\n\r]{1,200})"', text)
    if m:
        payload = _cleanup_clipboard_candidate(m.group(1))
        if payload:
            return payload

    payload = _cleanup_clipboard_candidate(text)
    return payload


def _parse_clipboard_from_dumpsys(text: str) -> Optional[str]:
    if not text:
        return None
    m = re.search(r'text="?([^"\n\r]{1,200})"?', text, flags=re.IGNORECASE)
    if m:
        return m.group(1).strip()
    m = re.search(r'"([^"\n\r]{1,200})"', text)
    if m:
        return m.group(1).strip()
    return None


def _extract_confirmation_code(text: str) -> Optional[str]:
    m = re.search(r"login code:\s*(\d{5})", text, flags=re.IGNORECASE)
    if m:
        return m.group(1)
    m = re.search(r"\b(\d{5})\b", text)
    if m:
        return m.group(1)
    return None


def _cleanup_clipboard_candidate(value: str) -> Optional[str]:
    if value is None:
        return None
    out = value.strip().strip('"').strip("'").strip()
    if not out:
        return None
    low = out.lower()
    if (
        low in {"0", "ok", "none", "null"}
        or "broadcast completed" in low
        or "broadcasting:" in low
        or "result=" in low
        or "intent {" in low
        or "clipper.get" in low
    ):
        return None
    return out


def _preview(text: str, max_len: int = 200) -> str:
    if not text:
        return ""
    compact = " ".join(str(text).split())
    if len(compact) <= max_len:
        return compact
    return compact[:max_len] + "..."
