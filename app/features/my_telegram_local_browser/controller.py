from __future__ import annotations

import random
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from app.features.fivesim.storage import load_current_account_record, update_account_record
from app.features.my_telegram_local_browser.telegram_code_fetch import fetch_mytelegram_login_code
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

BROWSER_STATE_DIR = Path("data/mytelegram_browser_state")
MYTELEGRAM_BACK_TO_DASHBOARD_TAP_XY = (75, 155)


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
      3) obtain confirmation code from Telegram service chat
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
                logger.info("mytelegram_login_only_success")
                logger.info("Local browser login completed. Browser session saved.")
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

        if _is_mytelegram_rate_limited(session.page):
            if logger:
                logger.warning("mytelegram_rate_limit_detected stage=post_confirmation")
                logger.info("mytelegram_retry_after=300s (recommended)")
            _mark_local_browser_login_state(
                phone_key=phone_key,
                success=False,
                reason="mytelegram_rate_limited",
            )
            return False, "mytelegram_rate_limited"

        if _is_mytelegram_rate_limited(session.page):
            if logger:
                logger.warning("mytelegram_rate_limit_detected stage=pre_code_phase")
                logger.info("mytelegram_retry_after=300s (recommended)")
            _mark_local_browser_login_state(
                phone_key=phone_key,
                success=False,
                reason="mytelegram_rate_limited",
            )
            return False, "mytelegram_rate_limited"

        if logger:
            logger.info("mytelegram_code_phase_started")
        code, code_reason = _resolve_confirmation_code(
            backend=backend,
            instance_name=instance_name,
            adb=adb,
            serial=serial,
            phone_key=phone_key,
            logger=logger,
        )
        if not code:
            fail_reason = code_reason or "telegram_code_not_found"
            _mark_local_browser_login_state(phone_key=phone_key, success=False, reason=fail_reason)
            return False, fail_reason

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
            logger.info("mytelegram_login_only_success")
            logger.info("Local browser login completed. Browser session saved.")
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
            logger.info("mytelegram_api_creation_success")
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


def run_fetch_telegram_web_login_code_flow(
    *,
    backend=None,
    instance_name: str | None = None,
    adb=None,
    serial: str | None = None,
    logger=None,
) -> tuple[bool, str | None, Optional[str]]:
    """
    Recovery: Fetch MyTelegram Code Only (no my.telegram request):
      1) open Telegram / service chat
      2) extract latest web login code
      3) persist code for reuse
    """
    account = load_current_account_record() or {}
    phone_key = account.get("phone_key")
    if not phone_key:
        return False, "no_current_account_phone", None

    if logger:
        logger.info("mytelegram_fetch_code_only_started phone_key=%s", phone_key)
    code, reason = _resolve_confirmation_code(
        backend=backend,
        instance_name=instance_name,
        adb=adb,
        serial=serial,
        phone_key=phone_key,
        logger=logger,
    )
    if not code:
        return False, reason or "telegram_code_not_found", None
    if logger:
        logger.info("mytelegram_fetch_code_only_done code=%s", code)
    return True, None, code


def _resolve_confirmation_code(
    *,
    backend=None,
    instance_name: str | None = None,
    adb=None,
    serial: str | None = None,
    phone_key: str,
    logger=None,
) -> tuple[Optional[str], Optional[str]]:
    if logger:
        logger.info("mytelegram_code_source=telegram_chat")
    code, reason = fetch_mytelegram_login_code(
        adb=adb,
        serial=serial,
        backend=backend,
        logger=logger,
    )
    if not code:
        return None, reason or "telegram_code_not_found"
    _persist_confirmation_code(phone_key=phone_key, code=code)
    if logger:
        logger.info("mytelegram_code_saved")
        logger.info("mytelegram_confirmation_code_saved source=telegram_chat")
    _tap_back_to_dashboard_after_code_save(adb=adb, serial=serial, logger=logger)
    return code, None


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


def _tap_back_to_dashboard_after_code_save(*, adb, serial: str | None, logger=None) -> None:
    if not adb or not serial:
        return
    x, y = MYTELEGRAM_BACK_TO_DASHBOARD_TAP_XY
    try:
        adb.shell(f"input tap {x} {y}", device=serial)
    except Exception as exc:
        if logger:
            logger.warning("mytelegram_code_back_to_dashboard_tap_failed error=%s", exc)
        return
    if logger:
        logger.info("mytelegram_code_back_to_dashboard_tap x=%s y=%s", x, y)


def _is_mytelegram_rate_limited(page) -> bool:
    try:
        text = (page.content() or "").lower()
    except Exception:
        return False
    markers = (
        "sorry, too many tries",
        "please try again later",
        "too many tries",
    )
    return any(marker in text for marker in markers)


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
