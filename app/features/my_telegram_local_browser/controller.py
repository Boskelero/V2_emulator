from __future__ import annotations

import random
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from app.features.fivesim.storage import load_current_account_record, update_account_record
from app.features.my_telegram_local_browser.app_creator import (
    create_or_extract_app_credentials,
    ensure_apps_page,
    submit_confirmation_code,
    submit_phone_number,
    wait_for_confirmation_prompt,
)
from app.features.my_telegram_local_browser.browser_launcher import (
    close_mytelegram_browser,
    launch_mytelegram_browser,
)

TELEGRAM_CHAT_OPEN_XY = (550, 490)
TELEGRAM_CODE_MESSAGE_XY = (200, 1110)
TELEGRAM_BACK_XY = (80, 155)
BROWSER_STATE_DIR = Path("data/mytelegram_browser_state")


def run_local_browser_login_flow(
    *,
    backend=None,
    instance_name: str | None = None,
    adb=None,
    serial: str | None = None,
    logger=None,
) -> tuple[bool, str | None]:
    """
    Local desktop browser login-only flow:
      1) open my.telegram.org in local browser
      2) submit phone
      3) obtain confirmation code (account cache -> Telegram-side extraction -> poll -> manual prompt)
      4) submit code
      5) wait for login/session to settle
      6) persist login metadata + storage state
    """
    account = load_current_account_record() or {}
    phone_number = (account.get("phone_number") or "").strip()
    phone_key = account.get("phone_key")
    if not phone_number or not phone_key:
        return False, "no_current_account_phone"

    state_path = _storage_state_path(phone_key)
    BROWSER_STATE_DIR.mkdir(parents=True, exist_ok=True)

    if logger:
        logger.info("mytelegram_local_browser_phase_started")
        logger.info("mytelegram_local_browser_phone=%s phone_key=%s", phone_number, phone_key)

    session, launch_reason = launch_mytelegram_browser(
        logger=logger,
        url="https://my.telegram.org",
        storage_state_path=state_path if state_path.exists() else None,
    )
    if not session:
        _mark_local_browser_login_state(phone_key=phone_key, success=False, reason=launch_reason or "local_browser_open_failed")
        return False, launch_reason or "local_browser_open_failed"

    try:
        if _is_logged_in_landing(session.page):
            _save_storage_state(session, state_path=state_path, logger=logger)
            _mark_local_browser_login_state(phone_key=phone_key, success=True, reason=None)
            if logger:
                logger.info("Local browser login completed. Session saved.")
            return True, None

        phone_ok, phone_reason = submit_phone_number(session.page, phone_number, logger=logger)
        if not phone_ok:
            _mark_local_browser_login_state(phone_key=phone_key, success=False, reason=phone_reason or "phone_submit_failed")
            return False, phone_reason or "phone_submit_failed"

        confirm_ok, confirm_reason = wait_for_confirmation_prompt(session.page, logger=logger)
        if not confirm_ok:
            _mark_local_browser_login_state(
                phone_key=phone_key,
                success=False,
                reason=confirm_reason or "confirmation_page_not_detected",
            )
            return False, confirm_reason or "confirmation_page_not_detected"

        if logger:
            logger.info("mytelegram_code_phase_started")
        code = _resolve_confirmation_code(
            backend=backend,
            instance_name=instance_name,
            adb=adb,
            serial=serial,
            phone_key=phone_key,
            logger=logger,
        )
        if not code:
            _mark_local_browser_login_state(phone_key=phone_key, success=False, reason="confirmation_code_unavailable")
            return False, "confirmation_code_unavailable"

        if logger:
            logger.info("mytelegram_extracted_code=%s", code)

        code_ok, code_reason = submit_confirmation_code(session.page, code, logger=logger)
        if not code_ok:
            _mark_local_browser_login_state(phone_key=phone_key, success=False, reason=code_reason or "code_submit_failed")
            return False, code_reason or "code_submit_failed"

        settle_wait = random.uniform(4.0, 6.0)
        if logger:
            logger.info("mytelegram_post_code_settle_wait=%.1fs", settle_wait)
        time.sleep(settle_wait)
        _log_post_login_signals(session.page, logger=logger)

        if not _is_logged_in_landing(session.page):
            _mark_local_browser_login_state(phone_key=phone_key, success=False, reason="local_browser_login_not_confirmed")
            return False, "local_browser_login_not_confirmed"

        _save_storage_state(session, state_path=state_path, logger=logger)
        _mark_local_browser_login_state(phone_key=phone_key, success=True, reason=None)
        if logger:
            logger.info("Local browser login completed. Session saved.")
        return True, None
    finally:
        close_mytelegram_browser(session, logger=logger)


def run_local_browser_create_api_flow(
    *,
    backend=None,
    instance_name: str | None = None,
    adb=None,
    serial: str | None = None,
    logger=None,
) -> tuple[bool, str | None]:
    """
    Local desktop browser API-create-only flow:
      1) open browser with saved state
      2) open /apps
      3) verify logged-in apps view
      4) create/extract API credentials
      5) persist credentials
    """
    account = load_current_account_record() or {}
    phone_key = account.get("phone_key")
    if not phone_key:
        return False, "no_current_account_phone"

    state_path = _storage_state_path(phone_key)
    if not state_path.exists():
        _mark_local_browser_api_state(phone_key=phone_key, success=False, reason="local_browser_not_logged_in")
        return False, "local_browser_not_logged_in"

    session, launch_reason = launch_mytelegram_browser(
        logger=logger,
        url="https://my.telegram.org/apps",
        storage_state_path=state_path,
    )
    if not session:
        _mark_local_browser_api_state(phone_key=phone_key, success=False, reason=launch_reason or "local_browser_open_failed")
        return False, launch_reason or "local_browser_open_failed"

    try:
        apps_ok, apps_reason = ensure_apps_page(session.page, logger=logger)
        if not apps_ok:
            _mark_local_browser_api_state(phone_key=phone_key, success=False, reason=apps_reason or "apps_page_open_failed")
            return False, apps_reason or "apps_page_open_failed"

        if not _is_apps_authenticated(session.page):
            _mark_local_browser_api_state(phone_key=phone_key, success=False, reason="local_browser_not_logged_in")
            return False, "local_browser_not_logged_in"

        if logger:
            logger.info("mytelegram_api_form_started")
        creds_ok, creds, creds_reason = create_or_extract_app_credentials(session.page, logger=logger, max_attempts=3)
        if not creds_ok or not creds:
            _mark_local_browser_api_state(phone_key=phone_key, success=False, reason=creds_reason or "api_create_failed")
            return False, creds_reason or "api_create_failed"

        _persist_mytelegram_success(
            phone_key=phone_key,
            api_id=creds["api_id"],
            api_hash=creds["api_hash"],
            app_title=creds["app_title"],
            short_name=creds["short_name"],
        )
        _save_storage_state(session, state_path=state_path, logger=logger)
        _mark_local_browser_api_state(phone_key=phone_key, success=True, reason=None)
        if logger:
            logger.info("mytelegram_api_saved")
        return True, None
    finally:
        close_mytelegram_browser(session, logger=logger)


def run_local_browser_mytelegram_flow(
    *,
    backend=None,
    instance_name: str | None = None,
    adb=None,
    serial: str | None = None,
    logger=None,
) -> tuple[bool, str | None]:
    """
    Backward-compatible combined flow:
    login-only -> create-api-only.
    """
    ok_login, reason_login = run_local_browser_login_flow(
        backend=backend,
        instance_name=instance_name,
        adb=adb,
        serial=serial,
        logger=logger,
    )
    if not ok_login:
        return False, reason_login or "local_browser_login_failed"
    return run_local_browser_create_api_flow(
        backend=backend,
        instance_name=instance_name,
        adb=adb,
        serial=serial,
        logger=logger,
    )


def _resolve_confirmation_code(
    *,
    backend=None,
    instance_name: str | None = None,
    adb=None,
    serial: str | None = None,
    phone_key: str,
    logger=None,
) -> Optional[str]:
    # 1) Immediate existing value in account.
    existing = _load_code_from_account()
    if existing:
        if logger:
            logger.info("local browser code source=account_cache")
        return existing

    # 2) Best-effort Telegram-side extraction reuse.
    if adb and serial:
        extracted = _try_extract_code_from_telegram_side(
            backend=backend,
            instance_name=instance_name,
            adb=adb,
            serial=serial,
            phone_key=phone_key,
            logger=logger,
        )
        if extracted:
            return extracted

    # 3) Poll account for code updates for a bounded wait.
    end = time.time() + 90
    while time.time() < end:
        code = _load_code_from_account()
        if code:
            if logger:
                logger.info("local browser code source=account_poll")
            return code
        time.sleep(3.0)

    # 4) Manual fallback prompt (manual tool).
    manual = input("Enter my.telegram confirmation code (or leave blank to cancel): ").strip()
    if manual:
        _persist_confirmation_code(phone_key=phone_key, code=manual)
        if logger:
            logger.info("local browser code source=manual_input")
            logger.info("mytelegram_confirmation_code_saved source=manual_input")
        return manual
    return None


def _load_code_from_account() -> Optional[str]:
    account = load_current_account_record() or {}
    mt = account.get("my_telegram") or {}
    for key in ("confirmation_code", "sms_code"):
        val = (mt.get(key) or account.get(key) or "").strip()
        if val:
            return val
    return None


def _try_extract_code_from_telegram_side(
    *,
    backend=None,
    instance_name: str | None = None,
    adb=None,
    serial: str,
    phone_key: str,
    logger=None,
) -> Optional[str]:
    """
    Coordinate-based Telegram-side extraction for local-browser my.telegram flow.
    """
    try:
        from app.features.telegram.flow import mytelegram_code as tg_code
    except Exception as exc:
        if logger:
            logger.debug("telegram code module unavailable: %s", exc)
        return None

    pkg = _resolve_telegram_package_for_code(adb=adb, serial=serial, logger=logger)
    try:
        ready = tg_code._ensure_telegram_foreground(  # type: ignore[attr-defined]
            adb=adb,
            serial=serial,
            logger=logger,
            backend=backend,
            instance_name=instance_name,
            package=pkg,
        )
        if not ready:
            return None
        tg_code._dismiss_common_popups(adb=adb, serial=serial, logger=logger)  # type: ignore[attr-defined]
    except Exception as exc:
        if logger:
            logger.debug("telegram foreground prep failed: %s", exc)
        return None

    wait_before_copy = 6.0
    if logger:
        logger.info("mytelegram_wait_before_code_copy=%.1fs", wait_before_copy)
    time.sleep(wait_before_copy)

    for attempt in range(1, 3):
        try:
            if logger:
                logger.info("mytelegram_open_chat_tap attempt=%s x=%s y=%s", attempt, TELEGRAM_CHAT_OPEN_XY[0], TELEGRAM_CHAT_OPEN_XY[1])
            adb.shell(
                f"input tap {TELEGRAM_CHAT_OPEN_XY[0]} {TELEGRAM_CHAT_OPEN_XY[1]}",
                device=serial,
                timeout=8,
            )
            time.sleep(random.uniform(1.2, 1.8))

            if logger:
                logger.info("mytelegram_copy_code_tap attempt=%s x=%s y=%s", attempt, TELEGRAM_CODE_MESSAGE_XY[0], TELEGRAM_CODE_MESSAGE_XY[1])
            adb.shell(
                f"input tap {TELEGRAM_CODE_MESSAGE_XY[0]} {TELEGRAM_CODE_MESSAGE_XY[1]}",
                device=serial,
                timeout=8,
            )
            time.sleep(1.0)

            xml_after = _dump_telegram_xml(adb=adb, serial=serial, filename=f"tg_local_code_after_{attempt}.xml")
            code_or_reason = _extract_confirmation_code_from_xml(xml_after)

            if logger:
                logger.info("mytelegram_back_to_chat_tap attempt=%s x=%s y=%s", attempt, TELEGRAM_BACK_XY[0], TELEGRAM_BACK_XY[1])
            adb.shell(
                f"input tap {TELEGRAM_BACK_XY[0]} {TELEGRAM_BACK_XY[1]}",
                device=serial,
                timeout=8,
            )
            time.sleep(0.9)
        except Exception as exc:
            if logger:
                logger.debug("telegram code extract attempt=%s error=%s", attempt, exc)
            code_or_reason = None
        if code_or_reason:
            _persist_confirmation_code(phone_key=phone_key, code=code_or_reason)
            if logger:
                logger.info("local browser code source=telegram_side attempt=%s", attempt)
                logger.info("mytelegram_confirmation_code_saved source=telegram_copy")
            return code_or_reason
        time.sleep(1.2)
    return None


def _resolve_telegram_package_for_code(*, adb, serial: str, logger=None) -> str:
    for pkg in ("org.telegram.messenger", "org.telegram.messenger.web"):
        try:
            out = adb.shell(f"pm list packages {pkg}", device=serial) or ""
            if pkg in out:
                return pkg
        except Exception as exc:
            if logger:
                logger.debug("package probe failed pkg=%s error=%s", pkg, exc)
    return "org.telegram.messenger"


def _persist_confirmation_code(*, phone_key: str, code: str) -> None:
    if not code:
        return
    update_account_record(
        phone_key,
        {
            "my_telegram": {
                "confirmation_code": code,
                "confirmation_code_received": True,
                "confirmation_code_received_at": datetime.now(timezone.utc).isoformat(),
            }
        },
    )


def _dump_telegram_xml(*, adb, serial: str, filename: str) -> str:
    remote_path = f"/sdcard/{filename}"
    adb.shell(f"uiautomator dump {remote_path}", device=serial, timeout=8)
    return adb.shell(f"cat {remote_path}", device=serial, timeout=8) or ""


def _extract_confirmation_code_from_xml(xml: str) -> Optional[str]:
    if not xml:
        return None
    # Prefer numeric 5-8 digit tokens.
    numeric = re.findall(r"\b(\d{5,8})\b", xml)
    if numeric:
        return numeric[0]

    # Fallback to mixed alnum tokens.
    tokens = re.findall(r"\b([A-Za-z0-9]{6,16})\b", xml)
    blacklist = {
        "telegram",
        "messages",
        "message",
        "confirmation",
        "code",
        "login",
        "settings",
        "chats",
    }
    for token in tokens:
        token_low = token.lower()
        if token_low in blacklist:
            continue
        if any(ch.isdigit() for ch in token) and any(ch.isalpha() for ch in token):
            return token
    return None


def _log_post_login_signals(page, *, logger=None) -> None:
    if not logger:
        return
    try:
        html = (page.content() or "").lower()
    except Exception:
        html = ""
    try:
        cookies = page.context.cookies()
    except Exception:
        cookies = []
    markers = [
        "your telegram core",
        "api development tools",
        "create new application",
        "app configuration",
    ]
    found = [m for m in markers if m in html]
    logger.info(
        "mytelegram_post_login_signals markers=%s cookies_present=%s current_url=%s",
        found,
        bool(cookies),
        getattr(page, "url", "unknown"),
    )


def _is_logged_in_landing(page) -> bool:
    try:
        html = (page.content() or "").lower()
    except Exception:
        html = ""
    try:
        cookies = page.context.cookies()
    except Exception:
        cookies = []
    if "my_login_phone" in html:
        return False
    markers = [
        "your telegram core",
        "api development tools",
        "create new application",
        "logout",
    ]
    return any(marker in html for marker in markers) or bool(cookies)


def _is_apps_authenticated(page) -> bool:
    try:
        html = (page.content() or "").lower()
    except Exception:
        html = ""
    if "my_login_phone" in html or "input id=\"my_login_phone\"" in html:
        return False
    markers = [
        "create new application",
        "api id",
        "api hash",
        "app_title",
        "app_shortname",
    ]
    return any(marker in html for marker in markers)


def _storage_state_path(phone_key: str) -> Path:
    return BROWSER_STATE_DIR / f"{phone_key}.json"


def _save_storage_state(session, *, state_path: Path, logger=None) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        session.context.storage_state(path=str(state_path))
        if logger:
            logger.info("local browser storage state saved: %s", state_path)
    except Exception as exc:
        if logger:
            logger.warning("local browser storage state save failed: %s", exc)


def _mark_local_browser_login_state(*, phone_key: str, success: bool, reason: str | None) -> None:
    now = datetime.now(timezone.utc).isoformat()
    patch = {
        "my_telegram": {
            "local_browser": {
                "login_completed": bool(success),
                "login_completed_at": now if success else None,
                "last_local_browser_method": "login_only",
                "last_local_browser_error": None if success else (reason or "unknown"),
            }
        }
    }
    update_account_record(phone_key, patch)


def _mark_local_browser_api_state(*, phone_key: str, success: bool, reason: str | None) -> None:
    now = datetime.now(timezone.utc).isoformat()
    patch = {
        "my_telegram": {
            "local_browser": {
                "api_completed": bool(success),
                "api_completed_at": now if success else None,
                "last_local_browser_method": "create_api_only",
                "last_local_browser_error": None if success else (reason or "unknown"),
            }
        }
    }
    update_account_record(phone_key, patch)


def _persist_mytelegram_success(
    *,
    phone_key: str,
    api_id: str,
    api_hash: str,
    app_title: str,
    short_name: str,
) -> None:
    update_account_record(
        phone_key,
        {
            "my_telegram": {
                "app_title": app_title,
                "short_name": short_name,
                "api_id": api_id,
                "api_hash": api_hash,
                "platform": "android",
                "configured": True,
                "creation_method": "local_browser",
                "creation_status": "success",
                "creation_reason": None,
                "creation_last_attempt_at": datetime.now(timezone.utc).isoformat(),
            }
        },
    )
