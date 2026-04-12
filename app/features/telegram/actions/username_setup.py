from __future__ import annotations

import random
import re
import time
from datetime import datetime, timezone
from typing import Optional

from app.features.fivesim.storage import load_current_account_record, update_account_record
from app.features.telegram.config import load_telegram_config


def set_telegram_username(
    *,
    adb,
    serial,
    logger=None,
    phone_key=None,
    max_attempts=3,
) -> tuple[bool, str | None]:
    """
    Manual username setup flow for already-logged-in Telegram accounts.
    Coordinate-based first version with retry on taken/invalid usernames.
    """
    if not adb or not serial:
        return False, "no_adb_or_serial"

    resolved_phone_key = _resolve_phone_key(phone_key)
    if logger:
        logger.info(
            "telegram_username_setup_started phone_key=%s max_attempts=%s",
            resolved_phone_key,
            max_attempts,
        )

    try:
        if not _ensure_telegram_foreground(adb=adb, serial=serial, logger=logger):
            reason = "telegram_not_foreground"
            _persist_username_state(
                phone_key=resolved_phone_key,
                username=None,
                username_set=False,
                error=reason,
                logger=logger,
            )
            return False, reason

        # 2) Settings button
        _tap(adb, serial, 670, 1787, logger, "username: tap Settings")
        time.sleep(1.0)

        # 3) Account
        _tap(adb, serial, 550, 760, logger, "username: tap Account")
        time.sleep(1.0)

        # 4) Add Username
        _tap(adb, serial, 450, 640, logger, "username: tap Add Username")
        time.sleep(1.0)

        # 5) Focus username field
        _tap(adb, serial, 470, 450, logger, "username: focus username field")
        time.sleep(0.4)

        used_usernames: set[str] = set()
        last_error: Optional[str] = None

        for attempt in range(1, max(1, int(max_attempts)) + 1):
            username = _generate_unique_username(used_usernames)
            used_usernames.add(username)
            if logger:
                logger.info(
                    "telegram_username_attempt=%s candidate=%s",
                    attempt,
                    username,
                )

            _tap(adb, serial, 470, 450, logger, "username: refocus field")
            _clear_text_input(adb, serial)
            _type_text(adb, serial, username)
            time.sleep(0.5)

            # 7) Submit approve button
            _tap(adb, serial, 995, 159, logger, "username: submit candidate")
            time.sleep(1.0)

            result, detail = _evaluate_username_submit_result(
                adb=adb,
                serial=serial,
                candidate=username,
                logger=logger,
            )

            if result == "success":
                if logger:
                    logger.info("telegram_username_success username=%s", username)
                _final_navigation_to_chats(adb=adb, serial=serial, logger=logger)
                returned_home = _verify_returned_home(adb=adb, serial=serial, logger=logger)
                if logger:
                    logger.info("telegram_username_returned_home=%s", returned_home)
                _persist_username_state(
                    phone_key=resolved_phone_key,
                    username=username,
                    username_set=True,
                    error=None,
                    logger=logger,
                )
                return True, None

            if result == "error":
                last_error = detail or "username_rejected"
                if logger:
                    logger.info(
                        "telegram_username_rejected attempt=%s candidate=%s reason=%s",
                        attempt,
                        username,
                        last_error,
                    )
                continue

            last_error = detail or "username_submit_unknown"
            if logger:
                logger.info(
                    "telegram_username_unknown_result attempt=%s candidate=%s detail=%s",
                    attempt,
                    username,
                    last_error,
                )

        final_reason = last_error or "username_not_set_after_retries"
        _persist_username_state(
            phone_key=resolved_phone_key,
            username=None,
            username_set=False,
            error=final_reason,
            logger=logger,
        )
        return False, final_reason
    except Exception as exc:
        reason = f"username_setup_exception:{exc}"
        _persist_username_state(
            phone_key=resolved_phone_key,
            username=None,
            username_set=False,
            error=reason,
            logger=logger,
        )
        if logger:
            logger.warning("telegram_username_setup_failed phone_key=%s reason=%s", resolved_phone_key, reason)
        return False, reason


def _evaluate_username_submit_result(*, adb, serial: str, candidate: str, logger=None) -> tuple[str, str | None]:
    """
    Returns:
      ("success", None) when username appears accepted
      ("error", "<reason>") when explicit taken/invalid marker appears
      ("unknown", "<reason>") otherwise
    """
    for poll in range(1, 4):
        xml = _dump_ui(adb=adb, serial=serial, name=f"tg_username_result_{poll}.xml", logger=logger)
        low = xml.lower()

        err = _detect_username_error(low)
        if err:
            return "error", err

        if _detect_username_success(low, candidate):
            return "success", None

        time.sleep(0.8)

    return "unknown", "username_submit_unknown"


def _detect_username_error(low_xml: str) -> str | None:
    error_markers = [
        "username is already taken",
        "this username is occupied",
        "invalid username",
        "not available",
    ]
    return next((m for m in error_markers if m in low_xml), None)


def _detect_username_success(low_xml: str, candidate: str) -> bool:
    # Success can manifest as leaving username-edit UI and landing on account page.
    if "username is available" in low_xml:
        return True

    on_edit_screen = _is_username_edit_screen(low_xml)
    on_account_screen = _is_account_screen(low_xml)
    has_candidate = candidate.lower() in low_xml

    if on_account_screen and has_candidate:
        return True
    if on_account_screen and not on_edit_screen:
        return True
    if has_candidate and not on_edit_screen:
        return True
    return False


def _is_username_edit_screen(low_xml: str) -> bool:
    markers = [
        "what can i use as my username",
        "this link opens a chat with you",
        "t.me/",
        "username is available",
    ]
    return any(m in low_xml for m in markers)


def _is_account_screen(low_xml: str) -> bool:
    markers = ["account", "phone number", "bio", "username"]
    hits = sum(1 for m in markers if m in low_xml)
    return hits >= 2


def _final_navigation_to_chats(*, adb, serial: str, logger=None) -> None:
    # 9) Success navigation
    _tap(adb, serial, 73, 158, logger, "username: back to settings")
    time.sleep(0.7)
    _tap(adb, serial, 165, 1800, logger, "username: open Chats tab")
    time.sleep(0.9)


def _verify_returned_home(*, adb, serial: str, logger=None) -> bool:
    xml = _dump_ui(adb=adb, serial=serial, name="tg_username_home.xml", logger=logger).lower()
    has_chats = "chats" in xml
    has_search_chats = "search chats" in xml
    if logger:
        logger.info(
            "telegram_username_home_markers chats=%s search_chats=%s",
            has_chats,
            has_search_chats,
        )
    return has_chats or has_search_chats


def _generate_unique_username(used: set[str]) -> str:
    first_words = [
        "nova",
        "signal",
        "delta",
        "lunar",
        "orbit",
        "solar",
        "echo",
        "vector",
        "astra",
        "cinder",
        "frost",
        "zenith",
        "pixel",
        "vivid",
        "ember",
        "drift",
    ]
    second_words = [
        "forge",
        "orbit",
        "haven",
        "trace",
        "canvas",
        "pulse",
        "nexus",
        "stream",
        "vault",
        "ripple",
        "bridge",
        "glow",
        "frame",
        "garden",
        "spark",
        "trail",
    ]

    for _ in range(60):
        base = f"{random.choice(first_words)}{random.choice(second_words)}"
        candidate = base
        # Keep suffix clean and short; mostly words-only, occasionally 2 digits.
        if random.random() < 0.45 and len(candidate) <= 14:
            candidate = f"{candidate}{random.randint(10, 99)}"
        candidate = candidate.lower()
        if not re.fullmatch(r"[a-z0-9]{8,16}", candidate):
            continue
        if candidate in used:
            continue
        return candidate

    # Fallback should still be readable.
    fallback = f"nova{random.choice(second_words)}{random.randint(10, 99)}"
    fallback = fallback.lower()
    return fallback[:16]


def _resolve_phone_key(phone_key: str | None) -> str | None:
    if phone_key:
        return phone_key
    current = load_current_account_record() or {}
    return current.get("phone_key")


def _persist_username_state(*, phone_key: str | None, username: str | None, username_set: bool, error: str | None, logger=None) -> None:
    if not phone_key:
        return
    payload = {
        "telegram": {
            "username_set": username_set,
            "username_last_error": error,
            "username_updated_at": datetime.now(timezone.utc).isoformat(),
        }
    }
    if username_set and username:
        payload["telegram"]["username"] = username
    try:
        update_account_record(phone_key, payload)
    except Exception as exc:
        if logger:
            logger.debug("telegram_username persistence failed: %s", exc)


def _ensure_telegram_foreground(*, adb, serial: str, logger=None) -> bool:
    pkg = load_telegram_config().package or "org.telegram.messenger"
    if _is_pkg_visible(adb=adb, serial=serial, pkg=pkg):
        return True

    try:
        adb.shell(f"am start -n {pkg}/.DefaultIcon", device=serial)
        time.sleep(1.5)
    except Exception as exc:
        if logger:
            logger.debug("telegram_username am start failed: %s", exc)

    if _is_pkg_visible(adb=adb, serial=serial, pkg=pkg):
        return True

    try:
        adb.shell(f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1", device=serial)
        time.sleep(1.8)
    except Exception as exc:
        if logger:
            logger.debug("telegram_username monkey start failed: %s", exc)

    visible = _is_pkg_visible(adb=adb, serial=serial, pkg=pkg)
    if logger:
        logger.info("telegram_username_foreground visible=%s pkg=%s", visible, pkg)
    return visible


def _is_pkg_visible(*, adb, serial: str, pkg: str) -> bool:
    try:
        adb.shell("uiautomator dump /sdcard/tg_username_focus.xml", device=serial)
        xml = adb.shell("cat /sdcard/tg_username_focus.xml", device=serial) or ""
        return pkg in xml
    except Exception:
        return False


def _clear_text_input(adb, serial: str) -> None:
    adb.shell("input keyevent 123", device=serial)  # MOVE_END
    for _ in range(28):
        adb.shell("input keyevent 67", device=serial)  # DEL


def _type_text(adb, serial: str, value: str) -> None:
    if not value:
        return
    adb.shell(f"input text {value}", device=serial)


def _tap(adb, serial: str, x: int, y: int, logger=None, label: str = "tap") -> None:
    adb.shell(f"input tap {x} {y}", device=serial)
    if logger:
        logger.info("%s at %s,%s", label, x, y)


def _dump_ui(*, adb, serial: str, name: str, logger=None) -> str:
    remote = f"/sdcard/{name}"
    try:
        adb.shell(f"uiautomator dump {remote}", device=serial)
        return adb.shell(f"cat {remote}", device=serial) or ""
    except Exception as exc:
        if logger:
            logger.debug("telegram_username dump failed (%s): %s", name, exc)
        return ""
