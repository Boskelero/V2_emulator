from __future__ import annotations

import re
import time
import html
from typing import Optional

from app.features.telegram.config import load_telegram_config
from app.features.telegram.flow.foreground import _ensure_telegram_foreground

COPY_CODE_TAP_XY = (675, 155)
LONG_PRESS_DURATION_MS = 800
WAIT_BEFORE_INTERACTION_SECONDS = 6.5
WAIT_AFTER_CHAT_TAP_SECONDS = 1.2
WAIT_AFTER_LONG_PRESS_SECONDS = 1.0
WAIT_AFTER_COPY_TAP_SECONDS = 0.8
WAIT_AFTER_PRIMARY_MESSAGE_TAP_SECONDS = 0.8
FIXED_CHAT_OPEN_TAP_XY = (500, 490)
FIXED_CHAT_OPEN_WAIT_SECONDS = 3.5
FIXED_MESSAGE_LONG_PRESS_XY = (550, 1400)
FIXED_COPY_TAP_XY = (675, 155)
POPUP_COPY_TAP_XY = (430, 1230)
PRIMARY_MESSAGE_NORMAL_TAP_XY = (120, 1340)
PRIMARY_POPUP_COPY_TAP_XY = (435, 1230)
CHAT_MATCH_TERMS = (
    "telegram",
    "service notifications",
    "login code",
    "web login code",
    "my.telegram.org",
    "confirmation code",
)
HEADER_TEXT_TERMS = ("search chats", "chats", "contacts", "settings")
CHAT_ROW_MIN_HEIGHT_PX = 90
CHAT_ROW_MIN_WIDTH_PX = 260
BUBBLE_MIN_HEIGHT_PX = 40
BUBBLE_MIN_WIDTH_PX = 140
LOGIN_CODE_TEXT_TERMS = ("web login code", "login code", "my.telegram.org", "confirmation code")
ROW_HINT_TERMS = ("web login code", "my.telegram.org", "dear", "service notifications")
ROW_GROUP_TOLERANCE_PX = 28
PREP_SETTLE_SECONDS = 2.5
PREP_CHAT_WAIT_SECONDS = 2.8
ZERO_CANDIDATES_RETRY_WAIT_SECONDS = 2.8
CHAT_SCREEN_MARKERS = (
    "message",
    "attach media",
    "record voice message",
    "emoji",
    "stickers",
    "gifs",
)
LAUNCHER_HOME_MARKERS = (
    "ld store",
    "system apps",
    "folder:",
    "sockstun",
)


def fetch_telegram_login_code(
    *,
    adb,
    serial: str | None,
    backend=None,
    prefer_fixed_path: bool = True,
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
    prep_ok, prep_reason = _prepare_telegram_for_code_read(
        adb=adb,
        serial=serial,
        backend=backend,
        logger=logger,
    )
    if not prep_ok:
        return None, prep_reason or "telegram_not_foreground"

    if prefer_fixed_path:
        if logger:
            logger.info("session_code_flow_fixed_path_used")
        code, reason = _try_extract_code_via_fixed_path(
            adb=adb,
            serial=serial,
            backend=backend,
            chat_already_opened=True,
            logger=logger,
        )
        if code:
            if logger:
                logger.info("session_code_flow_fixed_path_success")
            return code, None
        if (reason or "").strip() == "clipboard_empty":
            if logger:
                logger.info("session_code_flow_fixed_path_clipboard_empty_stop")
            _capture_ui_debug_dump(adb=adb, serial=serial, logger=logger, tag="clipboard_empty")
            return None, "clipboard_empty"
        if (reason or "").strip() in {"session_code_not_found", "telegram_code_message_not_found"}:
            _capture_ui_debug_dump(adb=adb, serial=serial, logger=logger, tag="code_not_found")
            return None, reason
        return None, reason or "session_code_not_found"

    for attempt in (1, 2):
        code, final_reason = _try_extract_code_via_selector_path(
            adb=adb,
            serial=serial,
            logger=logger,
            attempt=attempt,
        )
        if code:
            return code, None

        if attempt == 1:
            if logger:
                logger.info("session_code_flow_retry_after_failure reason=%s", final_reason or "session_code_not_found")
            time.sleep(0.8)
            continue

        if (final_reason or "").strip() == "clipboard_empty":
            _capture_ui_debug_dump(adb=adb, serial=serial, logger=logger, tag="clipboard_empty")
            return None, "clipboard_empty"
        if (final_reason or "").strip() in {"session_code_not_found", "telegram_code_message_not_found"}:
            _capture_ui_debug_dump(adb=adb, serial=serial, logger=logger, tag="code_not_found")
            return None, final_reason
        return None, final_reason or "session_code_not_found"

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
        prefer_fixed_path=True,
        logger=logger,
    )


def fetch_telegram_login_code_for_telethon(
    *,
    adb,
    serial: str | None,
    backend=None,
    logger=None,
) -> tuple[Optional[str], Optional[str]]:
    if logger:
        logger.info("telethon_code_fetch_ui_text_try")
    code, reason = fetch_telegram_login_code(
        adb=adb,
        serial=serial,
        backend=backend,
        prefer_fixed_path=True,
        logger=logger,
    )
    if code:
        if logger:
            logger.info("telethon_code_extract_success source=ui_text")
        return code, None

    if not serial:
        return None, reason or "no_serial"

    if logger:
        logger.info("telethon_code_fetch_long_press_fallback")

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
        return None, reason or "telegram_not_foreground"

    opened, open_reason = _open_telegram_service_chat_fixed_tap(
        adb=adb,
        serial=serial,
        backend=backend,
        logger=logger,
    )
    if not opened:
        return None, open_reason or reason or "telegram_service_chat_not_found"

    time.sleep(FIXED_CHAT_OPEN_WAIT_SECONDS)
    if not _ensure_inside_telegram_chat_or_recover(
        adb=adb,
        serial=serial,
        backend=backend,
        use_fixed_tap=True,
        logger=logger,
    ):
        return None, "session_not_in_telegram_chat"

    x, y = FIXED_MESSAGE_LONG_PRESS_XY
    if logger:
        logger.info("telethon_code_long_press_message x=%s y=%s duration_ms=%s", x, y, LONG_PRESS_DURATION_MS)
    long_press_ok, long_press_reason = _long_press_code_message_fixed(
        adb=adb,
        serial=serial,
        logger=logger,
    )
    if not long_press_ok:
        long_press_ok, long_press_reason = _long_press_code_message(
            adb=adb,
            serial=serial,
            logger=logger,
        )
        if not long_press_ok:
            return None, long_press_reason or reason or "telegram_code_message_not_found"

    time.sleep(WAIT_AFTER_LONG_PRESS_SECONDS)
    code, copy_reason = _copy_code_after_long_press_with_state_retry(
        adb=adb,
        serial=serial,
        logger=logger,
        use_retry_reader=True,
        max_attempts=3,
        min_wait=0.8,
        max_wait=1.2,
        log_attempts=True,
    )
    if code:
        if logger:
            logger.info("telethon_code_copy_success")
            logger.info("telethon_code_extract_success source=long_press_clipboard")
        return code, None
    return None, copy_reason or reason or "session_code_not_found"


def _try_extract_code_via_selector_path(*, adb, serial: str, logger=None, attempt: int) -> tuple[Optional[str], Optional[str]]:
    if logger:
        logger.info("session_code_flow_open_chat attempt=%s", attempt)
    opened, open_reason = _open_telegram_service_chat(adb=adb, serial=serial, logger=logger)
    if not opened:
        return None, open_reason or "telegram_service_chat_not_found"
    if logger:
        logger.info("session_code_flow_chat_opened_wait=%.1fs", WAIT_AFTER_CHAT_TAP_SECONDS)
    time.sleep(WAIT_AFTER_CHAT_TAP_SECONDS)

    if not _ensure_inside_telegram_chat_or_recover(
        adb=adb,
        serial=serial,
        backend=None,
        use_fixed_tap=False,
        logger=logger,
    ):
        return None, "session_not_in_telegram_chat"

    ui_code, ui_count, wrong_screen = _extract_code_from_current_chat_ui(
        adb=adb,
        serial=serial,
        logger=logger,
        return_count=True,
    )
    if ui_code:
        if logger:
            logger.info("session_code_flow_extracted_code source=ui_dump code=%s", ui_code)
        return ui_code, None
    if ui_count == 0 or wrong_screen:
        if logger:
            if ui_count == 0:
                logger.info("session_code_flow_zero_candidates_retry")
            logger.info("session_code_flow_reopen_chat_retry")
        if wrong_screen:
            if logger:
                logger.info("session_code_flow_recover_reopen_telegram")
            _ensure_telegram_foreground(
                adb=adb,
                serial=serial,
                logger=logger,
                backend=None,
                instance_name=None,
                package=load_telegram_config().package,
            )
        _open_telegram_service_chat(adb=adb, serial=serial, logger=logger)
        time.sleep(ZERO_CANDIDATES_RETRY_WAIT_SECONDS)
        ui_code, second_count, second_wrong_screen = _extract_code_from_current_chat_ui(
            adb=adb,
            serial=serial,
            logger=logger,
            return_count=True,
        )
        if logger:
            logger.info("session_code_flow_second_ui_dump_count=%s", second_count)
        if ui_code:
            if logger:
                logger.info("session_code_flow_extracted_code source=ui_dump code=%s", ui_code)
            return ui_code, None
        if second_wrong_screen:
            if logger:
                logger.info("session_code_flow_abort_not_in_chat")
            return None, "session_not_in_telegram_chat"

    if logger:
        logger.info("session_code_flow_falling_back_to_clipboard")
        logger.info("session_code_flow_long_press attempt=%s", attempt)
    long_press_ok, long_press_reason = _long_press_code_message(adb=adb, serial=serial, logger=logger)
    if not long_press_ok:
        return None, long_press_reason or "telegram_code_message_not_found"
    time.sleep(WAIT_AFTER_LONG_PRESS_SECONDS)
    return _copy_code_after_long_press_with_state_retry(
        adb=adb,
        serial=serial,
        logger=logger,
        use_retry_reader=False,
    )


def _try_extract_code_via_fixed_path(
    *,
    adb,
    serial: str,
    backend=None,
    chat_already_opened: bool = False,
    logger=None,
) -> tuple[Optional[str], Optional[str]]:
    if not chat_already_opened:
        opened, open_reason = _open_telegram_service_chat_fixed_tap(
            adb=adb,
            serial=serial,
            backend=backend,
            logger=logger,
        )
        if not opened:
            return None, open_reason or "telegram_service_chat_not_found"
        if logger:
            logger.info("session_code_flow_chat_fixed_wait=3.5s")
        time.sleep(FIXED_CHAT_OPEN_WAIT_SECONDS)

    if not _ensure_inside_telegram_chat_or_recover(
        adb=adb,
        serial=serial,
        backend=backend,
        use_fixed_tap=True,
        logger=logger,
    ):
        return None, "session_not_in_telegram_chat"

    primary_code, primary_reason = _copy_code_via_primary_popup_path(
        adb=adb,
        serial=serial,
        logger=logger,
    )
    if primary_code:
        return primary_code, None

    ui_code, ui_count, wrong_screen = _extract_code_from_current_chat_ui(
        adb=adb,
        serial=serial,
        logger=logger,
        return_count=True,
    )
    if ui_code:
        if logger:
            logger.info("session_code_flow_extracted_code source=ui_dump code=%s", ui_code)
        return ui_code, None
    if ui_count == 0 or wrong_screen:
        if logger:
            if ui_count == 0:
                logger.info("session_code_flow_zero_candidates_retry")
            logger.info("session_code_flow_reopen_chat_retry")
        if wrong_screen:
            if logger:
                logger.info("session_code_flow_recover_reopen_telegram")
            _ensure_telegram_foreground(
                adb=adb,
                serial=serial,
                logger=logger,
                backend=backend,
                instance_name=None,
                package=load_telegram_config().package,
            )
        _open_telegram_service_chat_fixed_tap(adb=adb, serial=serial, backend=backend, logger=logger)
        time.sleep(ZERO_CANDIDATES_RETRY_WAIT_SECONDS)
        ui_code, second_count, second_wrong_screen = _extract_code_from_current_chat_ui(
            adb=adb,
            serial=serial,
            logger=logger,
            return_count=True,
        )
        if logger:
            logger.info("session_code_flow_second_ui_dump_count=%s", second_count)
        if ui_code:
            if logger:
                logger.info("session_code_flow_extracted_code source=ui_dump code=%s", ui_code)
            return ui_code, None
        if second_wrong_screen:
            if logger:
                logger.info("session_code_flow_abort_not_in_chat")
            return None, "session_not_in_telegram_chat"

    if logger:
        logger.info("session_code_flow_falling_back_to_clipboard")
        logger.info(
            "session_code_flow_copy_primary_path_failed reason=%s",
            primary_reason or "session_code_not_found",
        )
    long_press_ok, long_press_reason = _long_press_code_message_fixed(adb=adb, serial=serial, logger=logger)
    if not long_press_ok:
        return None, long_press_reason or "telegram_code_message_not_found"
    time.sleep(WAIT_AFTER_LONG_PRESS_SECONDS)
    return _copy_code_after_long_press_with_state_retry(
        adb=adb,
        serial=serial,
        logger=logger,
        use_retry_reader=True,
        max_attempts=3,
        min_wait=0.8,
        max_wait=1.2,
        log_attempts=True,
    )


def _prepare_telegram_for_code_read(*, adb, serial: str, backend=None, logger=None) -> tuple[bool, Optional[str]]:
    if logger:
        logger.info("session_code_flow_prep_start")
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
        return False, "telegram_not_foreground"
    if logger:
        logger.info("session_code_flow_prep_foreground_ok")
    time.sleep(PREP_SETTLE_SECONDS)
    if _is_chat_list_or_dashboard_visible(adb=adb, serial=serial, logger=logger):
        if logger:
            logger.info("session_code_flow_prep_chat_list_verified")
    else:
        _dismiss_session_telegram_popups(adb=adb, serial=serial, logger=logger)
        if _is_chat_list_or_dashboard_visible(adb=adb, serial=serial, logger=logger):
            if logger:
                logger.info("session_code_flow_prep_chat_list_verified")
        else:
            if logger:
                logger.info("session_code_flow_recover_reopen_telegram")
            _ensure_telegram_foreground(
                adb=adb,
                serial=serial,
                logger=logger,
                backend=backend,
                instance_name=None,
                package=package,
            )
            if not _is_chat_list_or_dashboard_visible(adb=adb, serial=serial, logger=logger):
                _dismiss_session_telegram_popups(adb=adb, serial=serial, logger=logger)
                if _is_chat_list_or_dashboard_visible(adb=adb, serial=serial, logger=logger):
                    if logger:
                        logger.info("session_code_flow_prep_chat_list_verified")
    opened, open_reason = _open_telegram_service_chat_fixed_tap(
        adb=adb,
        serial=serial,
        backend=backend,
        logger=logger,
    )
    if not opened:
        return False, open_reason or "telegram_service_chat_not_found"
    time.sleep(PREP_CHAT_WAIT_SECONDS)
    if not _ensure_inside_telegram_chat_or_recover(
        adb=adb,
        serial=serial,
        backend=backend,
        use_fixed_tap=True,
        logger=logger,
    ):
        return False, "session_not_in_telegram_chat"
    return True, None


def _is_chat_list_or_dashboard_visible(*, adb, serial: str, logger=None) -> bool:
    ui_xml = _dump_ui_xml(adb=adb, serial=serial, logger=logger, tag="prep_dashboard")
    if not ui_xml:
        return False
    candidates = _extract_visible_text_candidates(ui_xml)
    if not candidates:
        return False
    joined = " ".join(candidates).lower()
    if _contains_launcher_home_markers(joined):
        return False
    return any(term in joined for term in HEADER_TEXT_TERMS)


def _dismiss_session_telegram_popups(*, adb, serial: str, logger=None) -> None:
    if logger:
        logger.info("session_code_flow_prep_popup_dismiss_start")
    actions = [
        "input tap 850 1430",
        "input tap 820 1100",
        "input tap 820 1100",
        "input keyevent 4",
    ]
    for command in actions:
        try:
            adb.shell(command, device=serial)
        except Exception:
            pass
        time.sleep(0.35)
    if logger:
        logger.info("session_code_flow_prep_popup_dismiss_done")


def _ensure_inside_telegram_chat_or_recover(
    *,
    adb,
    serial: str,
    backend=None,
    use_fixed_tap: bool,
    logger=None,
) -> bool:
    if _is_inside_telegram_chat_screen(adb=adb, serial=serial, logger=logger):
        return True
    if logger:
        logger.info("session_code_flow_recover_reopen_telegram")
    _ensure_telegram_foreground(
        adb=adb,
        serial=serial,
        logger=logger,
        backend=backend,
        instance_name=None,
        package=load_telegram_config().package,
    )
    _dismiss_session_telegram_popups(adb=adb, serial=serial, logger=logger)
    if logger:
        logger.info("session_code_flow_recover_reopen_chat")
    if use_fixed_tap:
        opened, _ = _open_telegram_service_chat_fixed_tap(adb=adb, serial=serial, backend=backend, logger=logger)
    else:
        opened, _ = _open_telegram_service_chat(adb=adb, serial=serial, logger=logger)
    if not opened:
        if logger:
            logger.info("session_code_flow_abort_not_in_chat")
        return False
    time.sleep(PREP_CHAT_WAIT_SECONDS)
    if _is_inside_telegram_chat_screen(adb=adb, serial=serial, logger=logger):
        return True
    if logger:
        logger.info("session_code_flow_abort_not_in_chat")
    return False


def _is_inside_telegram_chat_screen(*, adb, serial: str, logger=None) -> bool:
    ui_xml = _dump_ui_xml(adb=adb, serial=serial, logger=logger, tag="chat_screen_verify")
    if not ui_xml:
        if logger:
            logger.info("session_code_flow_chat_screen_not_verified")
        return False
    candidates = _extract_visible_text_candidates(ui_xml)
    joined = " ".join(candidates).lower()
    if _contains_launcher_home_markers(joined):
        if logger:
            logger.info("session_code_flow_chat_screen_not_verified")
        return False
    if any(marker in joined for marker in CHAT_SCREEN_MARKERS):
        if logger:
            logger.info("session_code_flow_chat_screen_verified")
        return True
    if logger:
        logger.info("session_code_flow_chat_screen_not_verified")
    return False


def _contains_launcher_home_markers(text_low: str) -> bool:
    low = (text_low or "").lower()
    return any(marker in low for marker in LAUNCHER_HOME_MARKERS)


def _extract_code_from_clipboard(*, adb, serial: str, logger=None) -> tuple[Optional[str], Optional[str]]:
    clipboard_text = _read_clipboard_text(adb=adb, serial=serial, logger=logger)
    if not clipboard_text:
        return None, "clipboard_empty"

    code = _extract_confirmation_code(clipboard_text)
    if not code:
        if logger:
            logger.info(
                "session_code_flow_clipboard_no_code preview=%s",
                _preview(clipboard_text),
            )
        return None, "session_code_not_found"

    if logger:
        logger.info("session_code_flow_extracted_code=%s", code)
    return code, None


def _extract_code_from_clipboard_with_retries(
    *,
    adb,
    serial: str,
    logger=None,
    max_attempts: int = 3,
    min_wait: float = 0.8,
    max_wait: float = 1.2,
    log_attempts: bool = False,
) -> tuple[Optional[str], Optional[str]]:
    for attempt in range(1, max_attempts + 1):
        if log_attempts and logger:
            logger.info("session_code_flow_clipboard_read_attempt=%s", attempt)
        clipboard_text = _read_clipboard_text(adb=adb, serial=serial, logger=logger)
        if clipboard_text:
            code = _extract_confirmation_code(clipboard_text)
            if code:
                if logger:
                    logger.info("session_code_flow_extracted_code=%s", code)
                return code, None
            if logger:
                logger.info(
                    "session_code_flow_clipboard_no_code preview=%s",
                    _preview(clipboard_text),
                )
            return None, "session_code_not_found"
        if attempt < max_attempts:
            time.sleep((min_wait + max_wait) / 2.0)
    return None, "clipboard_empty"


def _open_telegram_service_chat_fixed_tap(*, adb, serial: str, backend=None, logger=None) -> tuple[bool, Optional[str]]:
    x, y = FIXED_CHAT_OPEN_TAP_XY
    try:
        adb.shell(f"input tap {x} {y}", device=serial)
    except Exception:
        return False, "telegram_service_chat_not_found"
    if logger:
        logger.info("session_code_flow_open_chat_fixed_tap x=%s y=%s", x, y)

    post_tap_ok = _ensure_telegram_foreground(
        adb=adb,
        serial=serial,
        logger=logger,
        backend=backend,
        instance_name=None,
        package=load_telegram_config().package,
    )
    if post_tap_ok:
        if logger:
            logger.info("session_code_flow_post_tap_foreground_ok")
        return True, None

    if logger:
        logger.info("session_code_flow_post_tap_foreground_lost")
        logger.info("session_code_flow_recover_reopen_telegram")
    recovered = _ensure_telegram_foreground(
        adb=adb,
        serial=serial,
        logger=logger,
        backend=backend,
        instance_name=None,
        package=load_telegram_config().package,
    )
    if not recovered:
        return False, "telegram_not_foreground_after_chat_tap"

    if logger:
        logger.info("session_code_flow_recover_reopen_chat")
    try:
        adb.shell(f"input tap {x} {y}", device=serial)
    except Exception:
        return False, "telegram_service_chat_not_found"
    post_retry_ok = _ensure_telegram_foreground(
        adb=adb,
        serial=serial,
        logger=logger,
        backend=backend,
        instance_name=None,
        package=load_telegram_config().package,
    )
    if post_retry_ok:
        if logger:
            logger.info("session_code_flow_post_tap_foreground_ok")
        return True, None
    if logger:
        logger.info("session_code_flow_post_tap_foreground_lost")
    return False, "telegram_not_foreground_after_chat_tap"


def _long_press_code_message_fixed(*, adb, serial: str, logger=None) -> tuple[bool, Optional[str]]:
    x, y = FIXED_MESSAGE_LONG_PRESS_XY
    try:
        adb.shell(f"input swipe {x} {y} {x} {y} {LONG_PRESS_DURATION_MS}", device=serial)
    except Exception:
        return False, "telegram_code_message_not_found"
    if logger:
        logger.info("session_code_flow_message_fixed_long_press x=%s y=%s", x, y)
    return True, None


def _long_press_code_message(*, adb, serial: str, logger=None) -> tuple[bool, Optional[str]]:
    ui_xml = _dump_ui_xml(adb=adb, serial=serial, logger=logger, tag="message_picker")
    candidate = _find_message_bubble_candidate(ui_xml)
    if not candidate:
        if logger:
            logger.warning("session_code_flow_message_bubble_not_found")
        return False, "telegram_code_message_not_found"

    bounds_raw, x, y, payload = candidate
    if logger:
        logger.info("session_code_flow_message_bubble_detected bounds=%s", bounds_raw)
    adb.shell(f"input swipe {x} {y} {x} {y} {LONG_PRESS_DURATION_MS}", device=serial)
    if logger:
        logger.info(
            "session_code_flow_message_long_press x=%s y=%s duration_ms=%s text=%s",
            x,
            y,
            LONG_PRESS_DURATION_MS,
            _preview(payload),
        )
    return True, None


def _copy_code_after_long_press_with_state_retry(
    *,
    adb,
    serial: str,
    logger=None,
    use_retry_reader: bool,
    max_attempts: int = 3,
    min_wait: float = 0.8,
    max_wait: float = 1.2,
    log_attempts: bool = False,
) -> tuple[Optional[str], Optional[str]]:
    detected_state = _detect_post_long_press_copy_state(adb=adb, serial=serial, logger=logger)
    primary_path = "popup" if detected_state == "popup" else "topbar"
    code, reason = _copy_code_via_path(
        adb=adb,
        serial=serial,
        logger=logger,
        path=primary_path,
        use_retry_reader=use_retry_reader,
        max_attempts=max_attempts,
        min_wait=min_wait,
        max_wait=max_wait,
        log_attempts=log_attempts,
    )
    if code:
        return code, None
    if (reason or "").strip() != "clipboard_empty":
        return None, reason

    if logger:
        logger.info("session_code_flow_clipboard_retry_alternate_path")

    retry_long_press_ok, retry_long_press_reason = _long_press_code_message_fixed(adb=adb, serial=serial, logger=logger)
    if not retry_long_press_ok:
        retry_long_press_ok, retry_long_press_reason = _long_press_code_message(adb=adb, serial=serial, logger=logger)
    if not retry_long_press_ok:
        return None, retry_long_press_reason or "telegram_code_message_not_found"
    time.sleep(WAIT_AFTER_LONG_PRESS_SECONDS)

    retry_detected_state = _detect_post_long_press_copy_state(adb=adb, serial=serial, logger=logger)
    alternate_path = "popup" if primary_path == "topbar" else "topbar"
    if retry_detected_state in {"topbar", "popup"} and retry_detected_state != primary_path:
        alternate_path = retry_detected_state
    return _copy_code_via_path(
        adb=adb,
        serial=serial,
        logger=logger,
        path=alternate_path,
        use_retry_reader=use_retry_reader,
        max_attempts=max_attempts,
        min_wait=min_wait,
        max_wait=max_wait,
        log_attempts=log_attempts,
    )


def _copy_code_via_primary_popup_path(*, adb, serial: str, logger=None) -> tuple[Optional[str], Optional[str]]:
    if logger:
        logger.info("session_code_flow_copy_primary_path_used")

    msg_x, msg_y = PRIMARY_MESSAGE_NORMAL_TAP_XY
    try:
        adb.shell(f"input tap {msg_x} {msg_y}", device=serial)
    except Exception:
        reason = "message_normal_tap_failed"
        if logger:
            logger.info("session_code_flow_copy_primary_path_failed reason=%s", reason)
        return None, reason
    if logger:
        logger.info("session_code_flow_message_normal_tap x=%s y=%s", msg_x, msg_y)
    time.sleep(WAIT_AFTER_PRIMARY_MESSAGE_TAP_SECONDS)

    copy_x, copy_y = PRIMARY_POPUP_COPY_TAP_XY
    try:
        adb.shell(f"input tap {copy_x} {copy_y}", device=serial)
    except Exception:
        reason = "copy_popup_tap_failed"
        if logger:
            logger.info("session_code_flow_copy_primary_path_failed reason=%s", reason)
        return None, reason
    if logger:
        logger.info("session_code_flow_copy_popup_tap x=%s y=%s", copy_x, copy_y)

    time.sleep(WAIT_AFTER_COPY_TAP_SECONDS)
    code, reason = _extract_code_from_clipboard_with_retries(
        adb=adb,
        serial=serial,
        logger=logger,
        max_attempts=3,
        min_wait=0.8,
        max_wait=1.2,
        log_attempts=True,
    )
    if code:
        if logger:
            logger.info("session_code_flow_copy_primary_path_success")
        return code, None

    failed_reason = reason or "session_code_not_found"
    if logger:
        logger.info("session_code_flow_copy_primary_path_failed reason=%s", failed_reason)
    return None, failed_reason


def _copy_code_via_path(
    *,
    adb,
    serial: str,
    logger=None,
    path: str,
    use_retry_reader: bool,
    max_attempts: int,
    min_wait: float,
    max_wait: float,
    log_attempts: bool,
) -> tuple[Optional[str], Optional[str]]:
    copy_path = "popup" if str(path).strip().lower() == "popup" else "topbar"
    if logger:
        logger.info("session_code_flow_copy_path=%s", copy_path)
    coords = POPUP_COPY_TAP_XY if copy_path == "popup" else FIXED_COPY_TAP_XY
    _tap_copy_button(adb=adb, serial=serial, logger=logger, coords=coords, fixed=True)
    time.sleep(WAIT_AFTER_COPY_TAP_SECONDS)
    if use_retry_reader:
        return _extract_code_from_clipboard_with_retries(
            adb=adb,
            serial=serial,
            logger=logger,
            max_attempts=max_attempts,
            min_wait=min_wait,
            max_wait=max_wait,
            log_attempts=log_attempts,
        )
    return _extract_code_from_clipboard(adb=adb, serial=serial, logger=logger)


def _detect_post_long_press_copy_state(*, adb, serial: str, logger=None) -> str:
    ui_xml = _dump_ui_xml(adb=adb, serial=serial, logger=logger, tag="post_long_press_state")
    state = _infer_post_long_press_copy_state(ui_xml)
    if logger:
        logger.info("session_code_flow_post_long_press_state=%s", state)
    return state


def _infer_post_long_press_copy_state(xml: str) -> str:
    if not xml:
        return "unknown"

    candidates = _extract_visible_text_candidates(xml)
    joined = " ".join(candidates).lower()
    popup_terms = ("reply", "copy", "forward", "pin", "delete")
    popup_signal_count = sum(1 for token in popup_terms if token in joined)
    if "copy" in joined and "reply" in joined and popup_signal_count >= 3:
        return "popup"

    copy_center = _find_keyword_center_in_ui_xml(xml, keywords=("copy",))
    if copy_center:
        _, center_y = copy_center
        if center_y >= 500:
            return "popup"
        return "topbar"

    if any(token in joined for token in ("message selected", "selected", "forward", "delete")):
        return "topbar"
    return "unknown"


def _find_keyword_center_in_ui_xml(xml: str, *, keywords: tuple[str, ...]) -> tuple[int, int] | None:
    if not xml:
        return None
    nodes = re.findall(r"<node\b[^>]*>", xml)
    best: tuple[int, int] | None = None
    for node in nodes:
        text = html.unescape(_extract_node_attr(node, "text") or "")
        content_desc = html.unescape(_extract_node_attr(node, "content-desc") or "")
        payload_low = f"{text} {content_desc}".lower().strip()
        if not payload_low:
            continue
        if not any(keyword in payload_low for keyword in keywords):
            continue
        bounds = _parse_bounds(_extract_node_attr(node, "bounds"))
        if not bounds:
            continue
        x1, y1, x2, y2 = bounds
        center = ((x1 + x2) // 2, (y1 + y2) // 2)
        if best is None or center[1] < best[1]:
            best = center
    return best


def _open_telegram_service_chat(*, adb, serial: str, logger=None) -> tuple[bool, Optional[str]]:
    ui_xml = _dump_ui_xml(adb=adb, serial=serial, logger=logger, tag="chat_picker")
    candidate = _find_telegram_chat_candidate(ui_xml, logger=logger)
    if candidate:
        bounds_raw, center_x, center_y, payload = candidate
        adb.shell(f"input tap {center_x} {center_y}", device=serial)
        if logger:
            logger.info("telegram_chat_candidate_selected bounds=%s text=%s", bounds_raw, _preview(payload))
            logger.info("telegram_chat_detected bounds=%s", bounds_raw)
            logger.info("session_code_flow_open_chat_tap x=%s y=%s", center_x, center_y)
        return True, None

    if logger:
        logger.warning("session_code_flow_service_chat_not_found")
    return False, "telegram_service_chat_not_found"


def _dump_ui_xml(*, adb, serial: str, logger=None, tag: str) -> str:
    remote_path = f"/sdcard/session_code_flow_{tag}_{int(time.time())}.xml"
    try:
        adb.shell(f"uiautomator dump {remote_path}", device=serial)
        return adb.shell(f"cat {remote_path}", device=serial) or ""
    except Exception as exc:
        if logger:
            logger.debug("session_code_flow_ui_dump_failed tag=%s error=%s", tag, exc)
        return ""


def _find_telegram_chat_candidate(xml: str, logger=None) -> tuple[str, int, int, str] | None:
    if not xml:
        return None
    nodes = re.findall(r"<node\b[^>]*>", xml)
    text_nodes = _collect_text_nodes(nodes)
    if not text_nodes:
        return None

    rows = _group_text_nodes_by_row(text_nodes)
    if not rows:
        return None

    screen_height = _estimate_screen_height(nodes)
    header_cutoff = max(72, int(screen_height * 0.06)) if screen_height else 72
    bottom_cutoff = int(screen_height * 0.92) if screen_height else 10_000

    preferred: tuple[int, int, str, int, int, str] | None = None
    fallback: tuple[int, int, str, int, int, str] | None = None

    for row in rows:
        bounds_raw = row["bounds_raw"]
        payload = row["payload"]
        payload_low = payload.lower()
        x1, y1, x2, y2 = row["bounds"]
        width = max(0, x2 - x1)
        height = max(0, y2 - y1)
        center_x = (x1 + x2) // 2
        center_y = (y1 + y2) // 2
        area = width * height

        if logger:
            logger.info("telegram_chat_row_candidate text=%s bounds=%s", _preview(payload), bounds_raw)

        normalized = payload_low.strip()
        if normalized in {"chats", "contacts", "settings"} or "search chats" in payload_low:
            if logger:
                logger.info("telegram_chat_row_rejected reason=header text=%s bounds=%s", _preview(payload), bounds_raw)
            continue

        if y2 <= header_cutoff or center_y < header_cutoff:
            if logger:
                logger.info("telegram_chat_row_rejected reason=header text=%s bounds=%s", _preview(payload), bounds_raw)
            continue
        if y1 >= bottom_cutoff:
            if logger:
                logger.info("telegram_chat_row_rejected reason=bottom_nav text=%s bounds=%s", _preview(payload), bounds_raw)
            continue
        if height < CHAT_ROW_MIN_HEIGHT_PX or width < CHAT_ROW_MIN_WIDTH_PX:
            if logger:
                logger.info("telegram_chat_row_rejected reason=not_chat_row text=%s bounds=%s", _preview(payload), bounds_raw)
            continue
        if "telegram" not in payload_low:
            if logger:
                logger.info("telegram_chat_row_rejected reason=no_telegram text=%s bounds=%s", _preview(payload), bounds_raw)
            continue

        has_hint = any(term in payload_low for term in ROW_HINT_TERMS)
        has_chat_term = any(term in payload_low for term in CHAT_MATCH_TERMS)
        if not has_chat_term:
            if logger:
                logger.info("telegram_chat_row_rejected reason=no_chat_terms text=%s bounds=%s", _preview(payload), bounds_raw)
            continue

        score = 0
        if "telegram" in payload_low:
            score += 100
        if "service notifications" in payload_low:
            score += 90
        if "web login code" in payload_low:
            score += 120
        if "my.telegram.org" in payload_low:
            score += 110
        if "dear" in payload_low:
            score += 40
        if "login code" in payload_low:
            score += 70
        if "confirmation code" in payload_low:
            score += 70
        if re.search(r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\b", payload_low):
            score += 20
        if re.search(r"\b\d{5,8}\b", payload_low):
            score += 50

        candidate = (score, area, bounds_raw, center_x, center_y, payload)
        if has_hint:
            if preferred is None or (candidate[0], candidate[1]) > (preferred[0], preferred[1]):
                preferred = candidate
        else:
            if fallback is None or (candidate[0], candidate[1]) > (fallback[0], fallback[1]):
                fallback = candidate

    selected = preferred or fallback
    if not selected:
        return None
    if logger:
        logger.info("telegram_chat_row_selected text=%s bounds=%s", _preview(selected[5]), selected[2])
    return selected[2], selected[3], selected[4], selected[5]


def _collect_text_nodes(nodes: list[str]) -> list[dict]:
    out: list[dict] = []
    for node in nodes:
        bounds_raw = _extract_node_attr(node, "bounds")
        bounds = _parse_bounds(bounds_raw)
        if not bounds:
            continue
        text = html.unescape(_extract_node_attr(node, "text"))
        content_desc = html.unescape(_extract_node_attr(node, "content-desc"))
        payload = " ".join(part for part in (text, content_desc) if part).strip()
        if not payload:
            continue
        out.append({
            "bounds": bounds,
            "bounds_raw": bounds_raw,
            "payload": payload,
        })
    return out


def _group_text_nodes_by_row(nodes: list[dict]) -> list[dict]:
    if not nodes:
        return []
    ordered = sorted(nodes, key=lambda n: (n["bounds"][1], n["bounds"][0]))
    rows: list[dict] = []
    for item in ordered:
        x1, y1, x2, y2 = item["bounds"]
        center_y = (y1 + y2) // 2
        placed = False
        for row in rows:
            row_y1, row_y2 = row["y1"], row["y2"]
            if not (center_y < row_y1 - ROW_GROUP_TOLERANCE_PX or center_y > row_y2 + ROW_GROUP_TOLERANCE_PX):
                row["x1"] = min(row["x1"], x1)
                row["y1"] = min(row["y1"], y1)
                row["x2"] = max(row["x2"], x2)
                row["y2"] = max(row["y2"], y2)
                row["texts"].append(item["payload"])
                placed = True
                break
        if not placed:
            rows.append({
                "x1": x1,
                "y1": y1,
                "x2": x2,
                "y2": y2,
                "texts": [item["payload"]],
            })

    normalized_rows: list[dict] = []
    for row in rows:
        seen = set()
        texts: list[str] = []
        for text in row["texts"]:
            key = text.strip().lower()
            if not key or key in seen:
                continue
            seen.add(key)
            texts.append(text.strip())
        x1, y1, x2, y2 = row["x1"], row["y1"], row["x2"], row["y2"]
        normalized_rows.append({
            "bounds": (x1, y1, x2, y2),
            "bounds_raw": f"[{x1},{y1}][{x2},{y2}]",
            "payload": " | ".join(texts),
        })
    return normalized_rows


def _find_message_bubble_candidate(xml: str) -> tuple[str, int, int, str] | None:
    if not xml:
        return None
    nodes = re.findall(r"<node\b[^>]*>", xml)
    screen_height = _estimate_screen_height(nodes)
    header_cutoff = max(180, int(screen_height * 0.16)) if screen_height else 180
    bottom_cutoff = int(screen_height * 0.92) if screen_height else 10_000
    best: tuple[int, int, str, int, int, str] | None = None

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
        if not any(term in payload_low for term in LOGIN_CODE_TEXT_TERMS):
            continue

        x1, y1, x2, y2 = bounds
        width = max(0, x2 - x1)
        height = max(0, y2 - y1)
        center_y = (y1 + y2) // 2
        if center_y < header_cutoff or y1 >= bottom_cutoff:
            continue
        if width < BUBBLE_MIN_WIDTH_PX or height < BUBBLE_MIN_HEIGHT_PX:
            continue

        score = 0
        if "web login code" in payload_low:
            score += 220
        if "my.telegram.org" in payload_low:
            score += 180
        if "login code" in payload_low:
            score += 140
        extracted = _extract_confirmation_code(payload)
        if extracted:
            score += 200

        area = width * height
        center_x = (x1 + x2) // 2
        candidate = (score, area, bounds_raw, center_x, center_y, payload)
        if best is None or (candidate[0], candidate[1]) > (best[0], best[1]):
            best = candidate

    if not best:
        return None
    return best[2], best[3], best[4], best[5]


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


def _estimate_screen_height(nodes: list[str]) -> int:
    max_y = 0
    for node in nodes:
        bounds = _parse_bounds(_extract_node_attr(node, "bounds"))
        if not bounds:
            continue
        max_y = max(max_y, bounds[3])
    return max_y


def _tap_copy_button(*, adb, serial: str, logger=None, coords: tuple[int, int] | None = None, fixed: bool = False) -> None:
    x, y = coords or COPY_CODE_TAP_XY
    adb.shell(f"input tap {x} {y}", device=serial)
    if logger:
        if fixed:
            logger.info("session_code_flow_copy_fixed_tap x=%s y=%s", x, y)
        else:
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


def _extract_code_from_current_chat_ui(
    *,
    adb,
    serial: str,
    logger=None,
    return_count: bool = False,
) -> Optional[str] | tuple[Optional[str], int, bool]:
    remote_path = f"/sdcard/session_code_flow_chat_{int(time.time())}.xml"
    try:
        adb.shell(f"uiautomator dump {remote_path}", device=serial)
        time.sleep(0.3)
        xml = adb.shell(f"cat {remote_path}", device=serial) or ""
    except Exception as exc:
        if logger:
            logger.debug("session_code_flow_ui_extract_dump_failed error=%s", exc)
        return (None, 0, False) if return_count else None

    candidates = _extract_visible_text_candidates(xml)
    joined_candidates = " ".join(candidates)
    wrong_screen = _contains_launcher_home_markers(joined_candidates)
    if logger:
        logger.info(
            "session_code_flow_ui_text_candidates count=%s preview=%s",
            len(candidates),
            _preview(" | ".join(candidates[:5])),
        )

    matched_codes: list[str] = []

    for idx, value in enumerate(candidates):
        low = value.lower()
        if any(term in low for term in LOGIN_CODE_TEXT_TERMS):
            if logger:
                logger.info("session_code_flow_direct_text_match_found")

            direct = _extract_confirmation_code(value)
            if direct:
                matched_codes.append(direct)

            window = " ".join(candidates[idx: idx + 4])
            nearby = _extract_confirmation_code(window)
            if nearby:
                matched_codes.append(nearby)

    if not matched_codes:
        joined = " ".join(candidates)
        if any(term in joined.lower() for term in LOGIN_CODE_TEXT_TERMS):
            if logger:
                logger.info("session_code_flow_direct_text_match_found")
            fallback = _extract_confirmation_code(joined)
            if fallback:
                matched_codes.append(fallback)

    if not matched_codes:
        return (None, len(candidates), wrong_screen) if return_count else None

    ordered_codes: list[str] = []
    seen_codes: set[str] = set()
    for code in matched_codes:
        if code in seen_codes:
            continue
        seen_codes.add(code)
        ordered_codes.append(code)

    if not ordered_codes:
        return (None, len(candidates), wrong_screen) if return_count else None

    latest_code = ordered_codes[-1]
    if logger:
        if len(ordered_codes) > 1:
            logger.info("session_code_flow_multiple_codes_found codes=%s", ordered_codes)
        logger.info("session_code_flow_direct_text_code_extracted_latest=%s", latest_code)
    return (latest_code, len(candidates), wrong_screen) if return_count else latest_code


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
    if not text:
        return None

    patterns = [
        r"(?:web\s+login\s+code|login\s+code|confirmation\s+code)\s*[:\-]?\s*([A-Za-z0-9]{5,40})",
        r"(?:this is your login code)\s*[:\-]?\s*([A-Za-z0-9]{5,40})",
        r"(?:my\.telegram\.org)[^\n\r]{0,120}?([A-Za-z0-9]{5,40})",
    ]
    for pattern in patterns:
        m = re.search(pattern, text, flags=re.IGNORECASE)
        if not m:
            continue
        token = (m.group(1) or "").strip()
        if _looks_like_web_login_token(token):
            return token

    if "login code" in text.lower() or "my.telegram.org" in text.lower():
        for token in re.findall(r"\b([A-Za-z0-9]{6,40})\b", text):
            if _looks_like_web_login_token(token):
                return token

    m = re.search(r"\b(\d{5})\b", text)
    if m:
        return m.group(1)
    return None


def _looks_like_web_login_token(token: str) -> bool:
    raw = (token or "").strip()
    if len(raw) < 5 or len(raw) > 40:
        return False
    if not raw.isalnum():
        return False
    has_alpha = any(ch.isalpha() for ch in raw)
    has_digit = any(ch.isdigit() for ch in raw)
    return has_alpha and has_digit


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
