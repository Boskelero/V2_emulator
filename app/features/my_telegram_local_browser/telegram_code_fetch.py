from __future__ import annotations

import html
import re
import time
from typing import Optional

from app.features.telegram.config import load_telegram_config
from app.features.telegram.flow.foreground import _ensure_telegram_foreground

MYTELEGRAM_CHAT_TAP_XY = (550, 530)
MYTELEGRAM_CODE_VALUE_TAP_XY = (140, 1115)
MYTELEGRAM_WAIT_BEFORE_INTERACTION_SECONDS = 6.5
MYTELEGRAM_WAIT_AFTER_CHAT_TAP_SECONDS = 3.5
MYTELEGRAM_WAIT_AFTER_CODE_TAP_SECONDS = 0.8
MYTELEGRAM_CLIPBOARD_ATTEMPTS = 3
MYTELEGRAM_CLIPBOARD_WAIT_SECONDS = 1.0


def fetch_mytelegram_login_code(
    *,
    adb,
    serial: str | None,
    backend=None,
    logger=None,
) -> tuple[Optional[str], Optional[str]]:
    if not adb:
        return None, "no_adb"
    if not serial:
        return None, "no_serial"

    if logger:
        logger.info("mytelegram_code_fetch_fixed_path_start")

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

    time.sleep(MYTELEGRAM_WAIT_BEFORE_INTERACTION_SECONDS)

    chat_x, chat_y = MYTELEGRAM_CHAT_TAP_XY
    adb.shell(f"input tap {chat_x} {chat_y}", device=serial)
    if logger:
        logger.info("mytelegram_code_chat_tap x=%s y=%s", chat_x, chat_y)
    time.sleep(MYTELEGRAM_WAIT_AFTER_CHAT_TAP_SECONDS)

    code_x, code_y = MYTELEGRAM_CODE_VALUE_TAP_XY
    adb.shell(f"input tap {code_x} {code_y}", device=serial)
    if logger:
        logger.info("mytelegram_code_value_tap x=%s y=%s", code_x, code_y)
    time.sleep(MYTELEGRAM_WAIT_AFTER_CODE_TAP_SECONDS)

    ui_code = _extract_code_from_current_chat_ui(adb=adb, serial=serial, logger=logger)
    if ui_code:
        if logger:
            logger.info("mytelegram_code_fetch_success")
        return ui_code, None

    for attempt in range(1, MYTELEGRAM_CLIPBOARD_ATTEMPTS + 1):
        if logger:
            logger.info("mytelegram_code_clipboard_read_attempt=%s", attempt)
        clipboard_text = _read_clipboard_text(adb=adb, serial=serial, logger=logger)
        if clipboard_text:
            code = _extract_confirmation_code(clipboard_text)
            if code:
                if logger:
                    logger.info("mytelegram_code_fetch_success")
                return code, None
            return None, "telegram_code_not_found"
        if attempt < MYTELEGRAM_CLIPBOARD_ATTEMPTS:
            time.sleep(MYTELEGRAM_CLIPBOARD_WAIT_SECONDS)

    return None, "clipboard_empty"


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
                "mytelegram_code_clipboard_raw command=%s preview=%s",
                command,
                _preview(raw),
            )
        text = _normalize_clipboard_output(raw)
        if text:
            return text

    try:
        dumpsys = adb.shell("dumpsys clipboard", device=serial) or ""
    except Exception:
        dumpsys = ""
    if logger:
        logger.info(
            "mytelegram_code_clipboard_raw command=%s preview=%s",
            "dumpsys clipboard",
            _preview(dumpsys),
        )
    return _parse_clipboard_from_dumpsys(dumpsys)


def _extract_code_from_current_chat_ui(*, adb, serial: str, logger=None) -> Optional[str]:
    remote_path = f"/sdcard/mytelegram_code_flow_chat_{int(time.time())}.xml"
    try:
        adb.shell(f"uiautomator dump {remote_path}", device=serial)
        time.sleep(0.3)
        xml = adb.shell(f"cat {remote_path}", device=serial) or ""
    except Exception as exc:
        if logger:
            logger.debug("mytelegram_code_ui_dump_failed error=%s", exc)
        return None

    candidates = _extract_visible_text_candidates(xml)
    if logger:
        logger.info("mytelegram_code_ui_text_candidates count=%s", len(candidates))

    if not candidates:
        return None

    joined = " ".join(candidates)
    code = _extract_confirmation_code(joined)
    if code:
        if logger:
            logger.info("mytelegram_code_direct_text_match_found")
            logger.info("mytelegram_code_direct_text_extracted=%s", code)
        return code

    return None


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

    return _cleanup_clipboard_candidate(text)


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
    if not text:
        return None

    patterns = [
        r"(?:web\s+login\s+code|login\s+code|confirmation\s+code)\s*[:\-]?\s*([A-Za-z0-9][A-Za-z0-9-]{3,62}[A-Za-z0-9])",
        r"(?:this is your login code)\s*[:\-]?\s*([A-Za-z0-9][A-Za-z0-9-]{3,62}[A-Za-z0-9])",
        r"(?:my\.telegram\.org)[^\n\r]{0,140}?([A-Za-z0-9][A-Za-z0-9-]{3,62}[A-Za-z0-9])",
    ]
    for pattern in patterns:
        m = re.search(pattern, text, flags=re.IGNORECASE)
        if not m:
            continue
        token = (m.group(1) or "").strip()
        if _looks_like_web_login_token(token):
            return token

    for token in re.findall(r"\b([A-Za-z0-9][A-Za-z0-9-]{3,62}[A-Za-z0-9])\b", text):
        if _looks_like_web_login_token(token) and ("-" in token or any(ch.isdigit() for ch in token)):
            return token

    m = re.search(r"\b(\d{5})\b", text)
    if m:
        return m.group(1)
    return None


def _looks_like_web_login_token(token: str) -> bool:
    raw = (token or "").strip()
    if len(raw) < 5 or len(raw) > 64:
        return False
    if not all(ch.isalnum() or ch == "-" for ch in raw):
        return False
    if raw.startswith("-") or raw.endswith("-"):
        return False
    has_alpha = any(ch.isalpha() for ch in raw)
    return has_alpha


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
