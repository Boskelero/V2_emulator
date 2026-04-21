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
MYTELEGRAM_MIN_TOKEN_LEN = 8
MYTELEGRAM_MAX_TOKEN_LEN = 64
MYTELEGRAM_TOKEN_DENYLIST = {
    "login",
    "code",
    "telegram",
    "web",
    "settings",
    "received",
    "verified",
    "your",
    "this",
    "message",
    "notifications",
    "clipboard",
}
MYTELEGRAM_STRONG_CONTEXT_PHRASES = (
    "web login code",
    "login code",
    "confirmation code",
    "my.telegram.org",
)


def fetch_mytelegram_login_code(
    *,
    adb,
    serial: str | None,
    backend=None,
    mytelegram_rate_limited: bool = False,
    allow_alternate_candidates: bool = False,
    logger=None,
) -> tuple[Optional[str], Optional[str]]:
    candidates, reason = fetch_mytelegram_login_code_candidates(
        adb=adb,
        serial=serial,
        backend=backend,
        mytelegram_rate_limited=mytelegram_rate_limited,
        allow_alternate_candidates=allow_alternate_candidates,
        logger=logger,
    )
    if not candidates:
        return None, reason or "telegram_code_not_found"
    return candidates[0], None


def fetch_mytelegram_login_code_candidates(
    *,
    adb,
    serial: str | None,
    backend=None,
    mytelegram_rate_limited: bool = False,
    allow_alternate_candidates: bool = False,
    logger=None,
) -> tuple[list[str], Optional[str]]:
    if not adb:
        return [], "no_adb"
    if not serial:
        return [], "no_serial"
    if mytelegram_rate_limited:
        if logger:
            logger.warning("mytelegram_code_fetch_skipped_rate_limited")
        return [], "mytelegram_rate_limited"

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
        return [], "telegram_not_foreground"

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

    ui_codes = _extract_codes_from_current_chat_ui(
        adb=adb,
        serial=serial,
        latest_visible_only=not allow_alternate_candidates,
        logger=logger,
    )
    if ui_codes:
        if logger:
            logger.info("mytelegram_code_fetch_success")
        return ui_codes, None

    for attempt in range(1, MYTELEGRAM_CLIPBOARD_ATTEMPTS + 1):
        if logger:
            logger.info("mytelegram_code_clipboard_read_attempt=%s", attempt)
        clipboard_text = _read_clipboard_text(adb=adb, serial=serial, logger=logger)
        if clipboard_text:
            code = _extract_confirmation_code(clipboard_text, logger=logger)
            if code:
                if logger:
                    logger.info("mytelegram_code_fetch_success")
                return [code], None
            return [], "telegram_code_not_found"
        if attempt < MYTELEGRAM_CLIPBOARD_ATTEMPTS:
            time.sleep(MYTELEGRAM_CLIPBOARD_WAIT_SECONDS)

    return [], "clipboard_empty"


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
    ranked = _extract_codes_from_current_chat_ui(adb=adb, serial=serial, latest_visible_only=True, logger=logger)
    return ranked[0] if ranked else None


def _extract_codes_from_current_chat_ui(*, adb, serial: str, latest_visible_only: bool = True, logger=None) -> list[str]:
    remote_path = f"/sdcard/mytelegram_code_flow_chat_{int(time.time())}.xml"
    try:
        adb.shell(f"uiautomator dump {remote_path}", device=serial)
        time.sleep(0.3)
        xml = adb.shell(f"cat {remote_path}", device=serial) or ""
    except Exception as exc:
        if logger:
            logger.debug("mytelegram_code_ui_dump_failed error=%s", exc)
        return []

    candidates = _extract_visible_text_candidates(xml)
    if logger:
        logger.info("mytelegram_code_ui_text_candidates count=%s", len(candidates))

    if not candidates:
        return []

    raw_candidates: list[str] = []
    for idx, value in enumerate(candidates):
        raw_candidates.extend(_extract_raw_token_candidates(value))
        # Include a short lookahead window to catch tokens split across adjacent UI nodes.
        window = " ".join(candidates[idx: idx + 4])
        if window and window != value:
            raw_candidates.extend(_extract_raw_token_candidates(window))

    valid_candidates = _filter_valid_token_candidates(raw_candidates, logger=logger)
    if not valid_candidates:
        return []

    ranked_candidates = _rank_confirmation_candidates(valid_candidates, " ".join(candidates), logger=logger)
    if not ranked_candidates:
        return []

    if logger:
        logger.info("mytelegram_code_direct_text_match_found")
        if len(ranked_candidates) > 1:
            logger.info("mytelegram_code_multiple_candidates_found values=%s", ranked_candidates)
        logger.info("mytelegram_code_direct_text_extracted=%s", ranked_candidates[0])
    if latest_visible_only and len(ranked_candidates) > 1:
        latest_visible = _pick_latest_visible_candidate(ranked_candidates, candidates)
        if logger:
            logger.info(
                "mytelegram_code_fetch_latest_visible_only chosen=%s all=%s",
                latest_visible,
                ranked_candidates,
            )
        selected = latest_visible if latest_visible else ranked_candidates[0]
        _log_selected_confirmation_candidate(
            raw_candidate=selected,
            normalized_candidate=_normalize_confirmation_candidate(selected),
            final_selected=selected,
            logger=logger,
        )
        return [selected]
    _log_selected_confirmation_candidate(
        raw_candidate=ranked_candidates[0],
        normalized_candidate=_normalize_confirmation_candidate(ranked_candidates[0]),
        final_selected=ranked_candidates[0],
        logger=logger,
    )
    return ranked_candidates


def _pick_latest_visible_candidate(ranked_candidates: list[str], visible_text_nodes: list[str]) -> Optional[str]:
    if not ranked_candidates:
        return None
    visible_low = [str(node or "").lower() for node in visible_text_nodes]
    best_token = ranked_candidates[0]
    best_position = -1
    best_rank = len(ranked_candidates) + 1
    for rank, token in enumerate(ranked_candidates):
        token_low = (token or "").lower()
        if not token_low:
            continue
        last_pos = -1
        for idx, node_text in enumerate(visible_low):
            if token_low in node_text:
                last_pos = idx
        if last_pos > best_position or (last_pos == best_position and rank < best_rank):
            best_token = token
            best_position = last_pos
            best_rank = rank
    return best_token


def _extract_visible_text_candidates(xml: str) -> list[str]:
    if not xml:
        return []
    values: list[str] = []
    nodes = re.findall(r"<node\b[^>]*>", xml)
    for node in nodes:
        text = html.unescape(_extract_node_attr(node, "text") or "").strip()
        if text:
            values.append(text)
        content_desc = html.unescape(_extract_node_attr(node, "content-desc") or "").strip()
        if content_desc:
            values.append(content_desc)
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


def _extract_confirmation_code(text: str, *, logger=None) -> Optional[str]:
    if not text:
        return None

    raw_candidates = _extract_raw_token_candidates(text)
    valid = _filter_valid_token_candidates(raw_candidates, logger=logger)
    if not valid:
        return None
    selected = _rank_and_select_confirmation_candidate(valid, text, logger=logger)
    if not selected:
        return None
    raw_selected = next(
        (
            candidate
            for candidate in raw_candidates
            if _normalize_confirmation_candidate(candidate) == selected
        ),
        selected,
    )
    _log_selected_confirmation_candidate(
        raw_candidate=raw_selected,
        normalized_candidate=_normalize_confirmation_candidate(raw_selected),
        final_selected=selected,
        logger=logger,
    )
    return selected


def validate_mytelegram_confirmation_code(value: str | None) -> tuple[bool, Optional[str]]:
    token = (value or "").strip()
    reason = _token_rejection_reason(token)
    return reason is None, reason


def _extract_raw_token_candidates(text: str) -> list[str]:
    if not text:
        return []
    token_pattern = r"-?[A-Za-z0-9][A-Za-z0-9_-]{6,62}[A-Za-z0-9]"
    patterns = [
        rf"(?:web\s+login\s+code|login\s+code|confirmation\s+code)\s*:?\s*({token_pattern})",
        rf"(?:this is your login code)\s*:?\s*({token_pattern})",
        rf"(?:my\.telegram\.org)[^\n\r]{{0,140}}?({token_pattern})",
    ]
    out: list[str] = []
    for pattern in patterns:
        for m in re.finditer(pattern, text, flags=re.IGNORECASE):
            token = _normalize_confirmation_candidate(m.group(1) or "")
            if token:
                out.append(token)
    for token in re.findall(token_pattern, text):
        tok = _normalize_confirmation_candidate(token or "")
        if tok:
            out.append(tok)
    return out


def _filter_valid_token_candidates(raw_candidates: list[str], *, logger=None) -> list[str]:
    valid: list[str] = []
    seen: set[str] = set()
    for candidate in raw_candidates:
        token = _normalize_confirmation_candidate(candidate or "")
        if not token or token in seen:
            continue
        seen.add(token)
        reason = _token_rejection_reason(token)
        if reason:
            if logger:
                logger.info("mytelegram_code_candidate_rejected value=%s reason=%s", token, reason)
            continue
        valid.append(token)
    return valid


def _rank_and_select_confirmation_candidate(
    valid_candidates: list[str],
    source_text: str,
    *,
    logger=None,
) -> Optional[str]:
    ranked = _rank_confirmation_candidates(valid_candidates, source_text, logger=logger)
    return ranked[0] if ranked else None


def _rank_confirmation_candidates(
    valid_candidates: list[str],
    source_text: str,
    *,
    logger=None,
) -> list[str]:
    if not valid_candidates:
        return []

    source_low = (source_text or "").lower()
    scored: list[tuple[str, int, int, int]] = []
    for idx, candidate in enumerate(valid_candidates):
        score, context_index = _score_confirmation_candidate(candidate, source_low)
        scored.append((candidate, score, context_index, idx))

    scored.sort(key=lambda item: (0 if item[2] >= 0 else 1, -item[1], item[2] if item[2] >= 0 else 10**9, item[3]))
    if logger:
        ranked_values = [f"{token}:score={score}:ctx={ctx}:order={order}" for token, score, ctx, order in scored]
        logger.info("mytelegram_code_ranked_candidates values=%s", ranked_values)
    return [token for token, _, _, _ in scored]


def _score_confirmation_candidate(token: str, source_low: str) -> tuple[int, int]:
    raw = (token or "").strip()
    score = 0

    has_alpha = any(ch.isalpha() for ch in raw)
    has_digit = any(ch.isdigit() for ch in raw)
    has_lower = any(ch.islower() for ch in raw)
    has_upper = any(ch.isupper() for ch in raw)
    if has_alpha and has_digit:
        score += 40
    if has_lower and has_upper:
        score += 12
    if has_digit:
        score += 8
    if "_" in raw or "-" in raw:
        score += 4
    if 10 <= len(raw) <= 20:
        score += 3

    context_index = _first_strong_context_index(raw, source_low)
    if context_index >= 0:
        score += 120
    return score, context_index


def _first_strong_context_index(token: str, source_low: str) -> int:
    if not token or not source_low:
        return -1
    token_low = token.lower()
    best_idx = -1
    for match in re.finditer(re.escape(token_low), source_low):
        start = match.start()
        win_start = max(0, start - 120)
        win_end = min(len(source_low), match.end() + 120)
        window = source_low[win_start:win_end]
        if any(phrase in window for phrase in MYTELEGRAM_STRONG_CONTEXT_PHRASES):
            if best_idx < 0 or start < best_idx:
                best_idx = start
    return best_idx


def _token_rejection_reason(token: str) -> Optional[str]:
    raw = _normalize_confirmation_candidate(token or "")
    if len(raw) < MYTELEGRAM_MIN_TOKEN_LEN:
        return "too_short"
    if len(raw) > MYTELEGRAM_MAX_TOKEN_LEN:
        return "too_long"
    if not all(ch.isalnum() or ch in {"_", "-"} for ch in raw):
        return "invalid_chars"
    # Leading '-' can be part of a valid MyTelegram confirmation code.
    if raw.endswith("-"):
        return "invalid_edge_dash"
    if raw.startswith("_") or raw.endswith("_"):
        return "invalid_edge_underscore"
    if raw.lower() in MYTELEGRAM_TOKEN_DENYLIST:
        return "denylisted_word"
    has_alpha = any(ch.isalpha() for ch in raw)
    if not has_alpha:
        return "no_alpha"
    has_digit_or_sep = any(ch.isdigit() for ch in raw) or ("_" in raw) or ("-" in raw)
    has_lower = any(ch.islower() for ch in raw)
    has_upper = any(ch.isupper() for ch in raw)
    if not (has_digit_or_sep or (has_lower and has_upper)):
        return "no_digit_separator_or_mixed_case"
    return None


def _extract_node_attr(node: str, attr: str) -> str:
    m = re.search(rf'{re.escape(attr)}="([^"]*)"', node)
    return m.group(1) if m else ""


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


def _normalize_confirmation_candidate(value: str) -> str:
    # Normalize whitespace only; preserve leading punctuation like '-' when present.
    return str(value or "").strip()


def _log_selected_confirmation_candidate(
    *,
    raw_candidate: str,
    normalized_candidate: str,
    final_selected: str,
    logger=None,
) -> None:
    if not logger:
        return
    logger.info("mytelegram_code_raw_candidate=%s", raw_candidate)
    logger.info("mytelegram_code_normalized_candidate=%s", normalized_candidate)
    logger.info("mytelegram_code_final_selected=%s", final_selected)
