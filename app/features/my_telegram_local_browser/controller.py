from __future__ import annotations

import ipaddress
import random
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional
import urllib.request

from app.features.proxy.country_match import (
    extract_proxy_country_code,
    resolve_runtime_country_selection,
)
from app.features.fivesim.storage import load_current_account_record, update_account_record
from app.features.my_telegram_local_browser.telegram_code_fetch import (
    fetch_mytelegram_login_code_candidates,
    validate_mytelegram_confirmation_code,
)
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
MYTELEGRAM_PROXY_PRECHECK_URL = "https://api.ipify.org?format=text"
MYTELEGRAM_PROXY_DIAGNOSTIC_URLS = [
    "http://api.ipify.org",
    "https://api.ipify.org?format=text",
    "https://example.com",
    "https://my.telegram.org",
]
HTTP_PROXY_LIST_PATH = Path("app/features/proxy/http-proxy-list.txt")
HTTP_PROXY_MAX_ATTEMPTS = 2
HTTP_PROXY_REMOVAL_REASONS = {
    "http_proxy_load_failed",
    "proxy_precheck_failed",
    "proxy_ip_check_failed",
    "local_browser_launch_failed",
    "mytelegram_open_failed",
    "browser_proxy_auth_not_supported",
    "proxy_navigation_failed",
}
APP_CREATION_RELATED_REASONS = {
    "app_title_field_missing",
    "app_short_name_field_missing",
    "app_url_field_missing",
    "app_description_field_missing",
    "app_creation_field_value_not_applied",
    "duplicate_short_name",
    "invalid_short_name",
    "url_invalid",
    "url_required",
    "description_required",
    "description_invalid",
    "title_required",
    "title_invalid",
    "platform_required",
    "field_validation_error",
    "app_creation_validation_unknown",
    "api_credentials_not_found",
    "create_application_button_missing",
    "app_creation_form_stuck",
    "app_creation_submit_no_navigation",
    "app_creation_submit_same_form_no_validation",
    "app_creation_submit_button_disabled",
    "app_creation_submit_platform_not_applied",
    "api_create_failed",
    "mytelegram_cooldown_active",
}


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

        if _is_mytelegram_rate_limited(session.page):
            if logger:
                logger.warning("mytelegram_rate_limit_detected stage=post_phone_submit")
                logger.info("mytelegram_retry_after=300s (recommended)")
            _mark_local_browser_login_state(
                phone_key=phone_key,
                success=False,
                reason="mytelegram_rate_limited",
            )
            return False, "mytelegram_rate_limited"

        confirm_ok, confirm_reason = wait_for_confirmation_prompt(session.page, logger=logger)
        if not confirm_ok:
            if confirm_reason == "mytelegram_rate_limited" or _is_mytelegram_rate_limited(session.page):
                if logger:
                    logger.warning("mytelegram_rate_limit_detected stage=confirmation_wait")
                    logger.info("mytelegram_retry_after=300s (recommended)")
                _mark_local_browser_login_state(
                    phone_key=phone_key,
                    success=False,
                    reason="mytelegram_rate_limited",
                )
                return False, "mytelegram_rate_limited"
            _mark_local_browser_login_state(
                phone_key=phone_key,
                success=False,
                reason=confirm_reason or "confirmation_page_not_detected",
            )
            return False, confirm_reason or "confirmation_page_not_detected"

        if _is_mytelegram_rate_limited(session.page):
            if logger:
                logger.warning("mytelegram_rate_limit_detected stage=confirmation_wait")
                logger.info("mytelegram_retry_after=300s (recommended)")
            _mark_local_browser_login_state(
                phone_key=phone_key,
                success=False,
                reason="mytelegram_rate_limited",
            )
            return False, "mytelegram_rate_limited"

        if not _is_fresh_confirmation_prompt(session.page):
            if logger:
                logger.warning("mytelegram_code_fetch_aborted_no_fresh_code")
            _mark_local_browser_login_state(
                phone_key=phone_key,
                success=False,
                reason="mytelegram_no_fresh_code",
            )
            return False, "mytelegram_no_fresh_code"

        if logger:
            logger.info("mytelegram_code_phase_started")
        pre_fetch_reason = _pre_code_fetch_reason(session.page, stage="pre_code_fetch", logger=logger)
        if pre_fetch_reason:
            if pre_fetch_reason == "mytelegram_rate_limited" and logger:
                logger.info("mytelegram_code_fetch_skipped reason=mytelegram_rate_limited")
            _mark_local_browser_login_state(
                phone_key=phone_key,
                success=False,
                reason=pre_fetch_reason,
            )
            return False, pre_fetch_reason
        code_candidates, code_reason = _resolve_confirmation_code_candidates(
            backend=backend,
            instance_name=instance_name,
            adb=adb,
            serial=serial,
            phone_key=phone_key,
            mytelegram_rate_limited=_is_mytelegram_rate_limited(session.page),
            allow_alternate_retry=False,
            logger=logger,
        )
        if not code_candidates:
            fail_reason = code_reason or "telegram_code_not_found"
            _mark_local_browser_login_state(phone_key=phone_key, success=False, reason=fail_reason)
            return False, fail_reason
        code = code_candidates[0]
        auth_snapshot_before_submit = _auth_page_snapshot(session.page)

        if logger:
            logger.info("mytelegram_extracted_code=%s", code)

        code_ok, code_reason = submit_confirmation_code(session.page, code, logger=logger)
        if not code_ok:
            post_code_reason = _post_code_submit_abort_reason(
                session.page,
                baseline_snapshot=auth_snapshot_before_submit,
                logger=logger,
            )
            fail_reason = post_code_reason or code_reason or "code_submit_failed"
            _mark_local_browser_login_state(phone_key=phone_key, success=False, reason=fail_reason)
            return False, fail_reason

        settle_wait = random.uniform(4.0, 6.0)
        if logger:
            logger.info("mytelegram_post_code_settle_wait=%.1fs", settle_wait)
        time.sleep(settle_wait)
        _log_post_login_signals(session.page, logger=logger)

        if not _is_logged_in_landing(session.page):
            post_code_reason = _post_code_submit_abort_reason(
                session.page,
                baseline_snapshot=auth_snapshot_before_submit,
                logger=logger,
            )
            if post_code_reason:
                if post_code_reason == "mytelegram_no_fresh_code" and logger:
                    logger.info("mytelegram_alternate_code_retry_skipped reason=possible_stale_codes")
                _mark_local_browser_login_state(
                    phone_key=phone_key,
                    success=False,
                    reason=post_code_reason,
                )
                return False, post_code_reason
            if len(code_candidates) > 1:
                alternate = code_candidates[1]
                if logger:
                    logger.info("mytelegram_code_retry_with_alternate candidate=%s", alternate)
                alt_ok, alt_reason = submit_confirmation_code(session.page, alternate, logger=logger)
                if not alt_ok:
                    if logger:
                        logger.info("mytelegram_code_alternate_failed reason=%s", alt_reason or "code_submit_failed")
                    _mark_local_browser_login_state(phone_key=phone_key, success=False, reason=alt_reason or "code_submit_failed")
                    return False, alt_reason or "code_submit_failed"

                alt_settle_wait = random.uniform(4.0, 6.0)
                if logger:
                    logger.info("mytelegram_post_code_settle_wait=%.1fs", alt_settle_wait)
                time.sleep(alt_settle_wait)
                _log_post_login_signals(session.page, logger=logger)
                if _is_logged_in_landing(session.page):
                    if logger:
                        logger.info("mytelegram_code_alternate_success")
                    _persist_confirmation_code(phone_key=phone_key, code=alternate)
                else:
                    if logger:
                        logger.info("mytelegram_code_alternate_failed reason=local_browser_login_not_confirmed")
                    _mark_local_browser_login_state(phone_key=phone_key, success=False, reason="local_browser_login_not_confirmed")
                    return False, "local_browser_login_not_confirmed"
            else:
                _mark_local_browser_login_state(phone_key=phone_key, success=False, reason="local_browser_login_not_confirmed")
                return False, "local_browser_login_not_confirmed"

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
    cooldown_active, cooldown_until, cooldown_remaining = _mytelegram_cooldown_status(phone_key)
    if cooldown_active:
        fail_reason = "mytelegram_cooldown_active"
        if logger:
            logger.warning(
                "mytelegram_cooldown_active until=%s remaining_seconds=%s",
                cooldown_until or "unknown",
                cooldown_remaining,
            )
        _mark_api_creation_retry_ready(
            phone_key=phone_key,
            reason=fail_reason,
            creation_method="local_browser",
            logger=logger,
        )
        _mark_local_browser_api_state(phone_key=phone_key, success=False, reason=fail_reason)
        return False, fail_reason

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
        creds_ok, creds, creds_reason = create_or_extract_app_credentials(
            session.page,
            logger=logger,
            max_attempts=3,
            phone_key=phone_key,
        )
        if logger:
            logger.info(
                "mytelegram_api_credentials_result ok=%s reason=%s url=%s",
                creds_ok,
                creds_reason or "none",
                getattr(session.page, "url", "unknown"),
            )
        if not creds_ok or not creds:
            _save_storage_state(session, state_path=state_path, logger=logger)
            _mark_api_creation_retry_ready(
                phone_key=phone_key,
                reason=creds_reason or "api_create_failed",
                creation_method="local_browser",
                logger=logger,
            )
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


def load_random_http_proxy(*, logger=None) -> tuple[Optional[dict[str, str]], Optional[str]]:
    proxy_config, _, reason = _load_random_http_proxy_entry(logger=logger)
    return proxy_config, reason


def _load_random_http_proxy_entry(
    *,
    logger=None,
    excluded_proxy_lines: Optional[set[str]] = None,
    rescue_strict_mode: bool = False,
) -> tuple[Optional[dict[str, str]], Optional[str], Optional[str]]:
    try:
        raw_lines = HTTP_PROXY_LIST_PATH.read_text(encoding="utf-8").splitlines()
    except Exception:
        return None, None, "http_proxy_list_empty"

    lines = [line.strip() for line in raw_lines if line and line.strip()]
    if not lines:
        return None, None, "http_proxy_list_empty"

    excluded = {str(item or "").strip() for item in (excluded_proxy_lines or set()) if str(item or "").strip()}

    selected_country, expected_code = resolve_runtime_country_selection()
    if logger:
        logger.info(
            "runtime_country_selection selected_country=%s expected_code=%s",
            selected_country or "-",
            expected_code or "-",
        )
    if rescue_strict_mode and logger:
        logger.info(
            "rescue_proxied_http_selection selected_country=%s expected_code=%s",
            selected_country or "-",
            expected_code or "-",
        )
    if not expected_code:
        if logger:
            logger.warning("unmapped_fivesim_country selected_country=%s", selected_country or "-")
        return None, None, "unmapped_fivesim_country"

    matching_candidates: list[tuple[str, dict[str, str], str]] = []
    for line in lines:
        if excluded and line in excluded:
            continue
        country_code = extract_proxy_country_code(line)
        if country_code != expected_code:
            continue
        proxy_config, parse_reason = _parse_http_proxy_line(line, logger=None)
        if not proxy_config:
            if logger:
                logger.debug("http_proxy_matching_line_invalid reason=%s line=%s", parse_reason or "unknown", line)
            continue
        matching_candidates.append((line, proxy_config, country_code))

    if logger:
        logger.info("http_matching_candidates count=%s", len(matching_candidates))
    if rescue_strict_mode and logger:
        logger.info("rescue_http_matching_candidates count=%s", len(matching_candidates))
    if not matching_candidates:
        if logger:
            logger.warning("no_matching_country_http_proxy")
            if rescue_strict_mode:
                logger.warning("rescue_blocked_no_matching_http_proxy")
        return None, None, "no_matching_country_http_proxy"

    selected, proxy_config, selected_country_code = random.choice(matching_candidates)
    if logger:
        host, port = _proxy_line_host_port(selected)
        logger.info("http_proxy_selected host=%s port=%s", host, port)
        logger.info("selected_http_proxy_country=%s", selected_country_code or "-")
        logger.info("http_proxy_loaded_success")
    return proxy_config, selected, None


def _parse_http_proxy_line(line: str, *, logger=None) -> tuple[Optional[dict[str, str]], Optional[str]]:
    parts = str(line or "").strip().split(":", 3)
    if len(parts) != 4:
        return None, "http_proxy_load_failed"

    host = (parts[0] or "").strip()
    port_raw = (parts[1] or "").strip()
    username = (parts[2] or "").strip()
    password = (parts[3] or "").strip()
    if not host or not username or not password:
        return None, "http_proxy_load_failed"

    try:
        port = int(port_raw)
    except Exception:
        return None, "http_proxy_load_failed"
    if port <= 0 or port > 65535:
        return None, "http_proxy_load_failed"

    if logger:
        logger.info("http_proxy_selected host=%s port=%s", host, port)

    proxy_config = {
        "server": f"http://{host}:{port}",
        "username": username,
        "password": password,
    }
    if logger:
        logger.info("http_proxy_loaded_success")
    return proxy_config, None


def _remove_http_proxy_from_list(proxy_line: str, *, logger=None) -> None:
    target = str(proxy_line or "").strip()
    if not target:
        return
    try:
        lines = HTTP_PROXY_LIST_PATH.read_text(encoding="utf-8").splitlines()
    except Exception:
        return

    removed = False
    kept: list[str] = []
    for line in lines:
        current = (line or "").strip()
        if (not removed) and current == target:
            removed = True
            continue
        kept.append(line)

    if not removed:
        return

    out = "\n".join(kept)
    if kept:
        out += "\n"
    HTTP_PROXY_LIST_PATH.write_text(out, encoding="utf-8")

    host, port = _proxy_line_host_port(target)
    if logger:
        logger.info("http_proxy_removed_from_list host=%s port=%s", host or "unknown", port or "unknown")


def _proxy_line_host_port(proxy_line: str) -> tuple[Optional[str], Optional[str]]:
    parts = str(proxy_line or "").strip().split(":", 3)
    if len(parts) < 2:
        return None, None
    host = (parts[0] or "").strip() or None
    port = (parts[1] or "").strip() or None
    return host, port


def _should_remove_proxy_on_failure(reason: str | None) -> bool:
    if _is_app_creation_related_reason(reason):
        return False
    return bool(reason and reason in HTTP_PROXY_REMOVAL_REASONS)


def _should_blacklist_proxy_on_rescue(reason: str | None) -> bool:
    token = str(reason or "").strip().lower()
    if not token:
        return False
    if token in {
        "proxy_matches_host_ip",
        "proxy_host_ip_unavailable",
    }:
        return True
    return _should_remove_proxy_on_failure(token)


def _host_public_ip_quiet(timeout: int = 8) -> Optional[str]:
    try:
        with urllib.request.urlopen(MYTELEGRAM_PROXY_PRECHECK_URL, timeout=timeout) as resp:
            raw = (resp.read() or b"").decode("utf-8", errors="ignore").strip()
    except Exception:
        return None
    return _extract_ip_candidate(raw)


def _is_app_creation_related_reason(reason: str | None) -> bool:
    token = str(reason or "").strip().lower()
    if not token:
        return False
    if token.startswith("app_creation_"):
        return True
    return token in APP_CREATION_RELATED_REASONS


def _parse_utc_datetime(raw: str | None) -> Optional[datetime]:
    text = str(raw or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except Exception:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _mytelegram_cooldown_status(phone_key: str) -> tuple[bool, Optional[str], int]:
    account = load_current_account_record() or {}
    if str(account.get("phone_key") or "").strip() != str(phone_key or "").strip():
        return False, None, 0
    mt_block = account.get("my_telegram") or {}
    next_allowed_raw = mt_block.get("next_allowed_mytg_attempt_at")
    next_allowed_dt = _parse_utc_datetime(str(next_allowed_raw or ""))
    if not next_allowed_dt:
        return False, None, 0
    now = datetime.now(timezone.utc)
    remaining_seconds = int((next_allowed_dt - now).total_seconds())
    if remaining_seconds <= 0:
        return False, next_allowed_dt.isoformat(), 0
    return True, next_allowed_dt.isoformat(), remaining_seconds


def _set_mytelegram_server_block_cooldown(phone_key: str, *, logger=None) -> Optional[str]:
    account = load_current_account_record() or {}
    if str(account.get("phone_key") or "").strip() != str(phone_key or "").strip():
        return None
    mt_block = account.get("my_telegram") if isinstance(account.get("my_telegram"), dict) else {}
    anti_abuse = mt_block.get("anti_abuse") if isinstance(mt_block.get("anti_abuse"), dict) else {}

    now = datetime.now(timezone.utc)
    day_key = now.date().isoformat()
    job_id = str(account.get("job_id") or "").strip()

    today_hits = int(anti_abuse.get("server_block_hits_today") or 0)
    if str(anti_abuse.get("server_block_hits_day") or "") != day_key:
        today_hits = 0
    total_hits = int(anti_abuse.get("server_block_total_hits") or 0)

    job_hits = 0
    if job_id and str(anti_abuse.get("server_block_job_id") or "") == job_id:
        job_hits = int(anti_abuse.get("server_block_hits_in_job") or 0)

    today_hits += 1
    total_hits += 1
    if job_id:
        job_hits += 1

    if today_hits >= 3:
        cooldown_tier = "same_day_repeated"
        wait_seconds = random.randint(8 * 3600, 12 * 3600)
    elif job_id and job_hits >= 2:
        cooldown_tier = "second_hit_same_job"
        wait_seconds = random.randint(2 * 3600, 4 * 3600)
    else:
        cooldown_tier = "first_hit"
        wait_seconds = random.randint(45 * 60, 90 * 60)

    next_allowed_at = (now + timedelta(seconds=wait_seconds)).isoformat()
    update_account_record(
        phone_key,
        {
            "my_telegram": {
                "next_allowed_mytg_attempt_at": next_allowed_at,
                "anti_abuse": {
                    "cooldown_required": True,
                    "cooldown_case": "telegram_server_block",
                    "cooldown_reason": "app_creation_server_generic_error",
                    "cooldown_tier": cooldown_tier,
                    "cooldown_set_at": now.isoformat(),
                    "cooldown_seconds": wait_seconds,
                    "server_block_hits_today": today_hits,
                    "server_block_hits_day": day_key,
                    "server_block_total_hits": total_hits,
                    "server_block_hits_in_job": job_hits,
                    "server_block_job_id": job_id or None,
                },
            }
        },
    )
    if logger:
        logger.info(
            "mytelegram_server_block_cooldown_set_until=%s tier=%s wait_seconds=%s",
            next_allowed_at,
            cooldown_tier,
            wait_seconds,
        )
    return next_allowed_at


def run_proxied_mytelegram_full_flow(
    *,
    backend=None,
    instance_name: str | None = None,
    adb=None,
    serial: str | None = None,
    logger=None,
    headless: bool = True,
    strict_rescue_mode: bool = False,
    excluded_proxy_lines: Optional[set[str]] = None,
    on_proxy_blacklist: Optional[Callable[[str], None]] = None,
    preferred_proxy_line: Optional[str] = None,
    on_proxy_selected: Optional[Callable[[str], None]] = None,
) -> tuple[bool, str | None]:
    """
    Proxied Playwright full flow:
      1) load random HTTP proxy from proxy list
      2) open my.telegram.org through proxy
      3) complete login with Telegram confirmation code
      4) open /apps and create/extract API credentials
      5) persist credentials + browser state
    """
    account = load_current_account_record() or {}
    phone_number = (account.get("phone_number") or "").strip()
    phone_key = account.get("phone_key")
    if not phone_number or not phone_key:
        return False, "no_current_account_phone"

    state_path = _storage_state_path(phone_key)
    BROWSER_STATE_DIR.mkdir(parents=True, exist_ok=True)
    last_failure_reason: str | None = None
    runtime_excluded_lines = {
        str(item or "").strip()
        for item in (excluded_proxy_lines or set())
        if str(item or "").strip()
    }
    locked_proxy_line = str(preferred_proxy_line or "").strip()

    def _blacklist_proxy_for_rescue(proxy_line: Optional[str], reason: str | None) -> None:
        if not strict_rescue_mode:
            return
        line = str(proxy_line or "").strip()
        if not line:
            return
        if not _should_blacklist_proxy_on_rescue(reason):
            return
        runtime_excluded_lines.add(line)
        if logger:
            logger.info("rescue_http_proxy_blacklisted line=%s reason=%s", line, str(reason or "unknown"))
        if on_proxy_blacklist:
            try:
                on_proxy_blacklist(line)
            except Exception as exc:
                if logger:
                    logger.warning("rescue_http_proxy_blacklist_callback_failed error=%s", exc)

    if strict_rescue_mode and logger:
        logger.info("rescue_mode=%s", "visible" if not headless else "headless")
        if not headless:
            logger.info("rescue_visible_browser_requested")
        logger.info("rescue_no_local_fallback_enforced")
        logger.info("rescue_single_proxy_mode_enabled")
        logger.info("rescue_no_same_click_proxy_swap")

    main_humanized_mode = (not strict_rescue_mode) and bool(headless)
    if main_humanized_mode and logger:
        logger.info("main_flow_humanized_mode_enabled")

    def _main_humanized_pause(*, log_name: str, min_seconds: float, max_seconds: float) -> None:
        if not main_humanized_mode:
            return
        wait_seconds = random.uniform(min_seconds, max_seconds)
        if logger:
            logger.info("%s sleep_seconds=%.2f", log_name, wait_seconds)
        time.sleep(wait_seconds)

    attempt_limit = 1 if strict_rescue_mode else HTTP_PROXY_MAX_ATTEMPTS

    for attempt in range(1, attempt_limit + 1):
        proxy_server_error_attempts = 0
        proxy_used_in_attempt = False
        rescue_used_proxy_reason: str | None = None
        if locked_proxy_line:
            proxy_line = locked_proxy_line
            proxy_config, parse_reason = _parse_http_proxy_line(proxy_line, logger=None)
            proxy_reason = parse_reason
            if proxy_config:
                _, expected_code = resolve_runtime_country_selection()
                selected_code = extract_proxy_country_code(proxy_line)
                if expected_code and selected_code != expected_code:
                    proxy_config = None
                    proxy_reason = "preferred_http_proxy_country_mismatch"
            if not proxy_config and logger:
                logger.warning(
                    "main_flow_same_proxy_fallback_unavailable reason=%s",
                    proxy_reason or "preferred_http_proxy_invalid",
                )
        else:
            proxy_config, proxy_line, proxy_reason = _load_random_http_proxy_entry(
                logger=logger,
                excluded_proxy_lines=runtime_excluded_lines if strict_rescue_mode else None,
                rescue_strict_mode=strict_rescue_mode,
            )

        if proxy_config and proxy_line and on_proxy_selected:
            try:
                on_proxy_selected(proxy_line)
            except Exception as exc:
                if logger:
                    logger.warning("mytelegram_proxy_selected_callback_failed error=%s", exc)

        if strict_rescue_mode and proxy_line:
            runtime_excluded_lines.add(str(proxy_line).strip())
        if not proxy_config:
            fail_reason = proxy_reason or "http_proxy_load_failed"
            last_failure_reason = fail_reason
            if strict_rescue_mode and fail_reason == "no_matching_country_http_proxy" and logger:
                logger.warning("rescue_blocked_no_matching_http_proxy")
            should_retry = False
            if _should_remove_proxy_on_failure(fail_reason) and proxy_line:
                if logger:
                    logger.warning("http_proxy_precheck_failed removing_proxy=%s reason=%s", proxy_line, fail_reason)
                _remove_http_proxy_from_list(proxy_line, logger=logger)
                should_retry = True
            _blacklist_proxy_for_rescue(proxy_line, fail_reason)
            if strict_rescue_mode and proxy_line and _should_blacklist_proxy_on_rescue(fail_reason):
                should_retry = True
            if should_retry and attempt < attempt_limit:
                if logger:
                    logger.info("http_proxy_retry attempt=%s", attempt + 1)
                continue
            if logger and attempt >= attempt_limit:
                logger.error("http_proxy_attempts_exhausted")
            _mark_proxied_browser_state(phone_key=phone_key, success=False, reason=fail_reason, headless=headless)
            return False, fail_reason

        proxy_server = str(proxy_config.get("server") or "")
        if logger:
            logger.info("mytelegram_proxied_flow_started headless=%s", headless)
            logger.info("mytelegram_proxied_proxy_loaded server=%s", proxy_server)
            if strict_rescue_mode:
                host, port = _proxy_line_host_port(proxy_line or "")
                logger.info("rescue_proxy_locked_for_attempt host=%s port=%s", host or "unknown", port or "unknown")

        session, launch_reason = launch_mytelegram_browser(
            logger=logger,
            url=MYTELEGRAM_PROXY_PRECHECK_URL,
            storage_state_path=state_path if state_path.exists() else None,
            proxy_config=proxy_config,
            headless=headless,
        )
        if not session:
            fail_reason = "proxy_precheck_failed" if (not launch_reason or launch_reason == "mytelegram_open_failed") else launch_reason
            last_failure_reason = fail_reason
            should_retry = False
            if logger:
                logger.error(
                    "mytelegram_proxied_precheck_launch_failed url=%s reason=%s",
                    MYTELEGRAM_PROXY_PRECHECK_URL,
                    launch_reason or "unknown",
                )
            if _should_remove_proxy_on_failure(fail_reason) and proxy_line:
                if logger:
                    logger.warning("http_proxy_precheck_failed removing_proxy=%s reason=%s", proxy_line, fail_reason)
                _remove_http_proxy_from_list(proxy_line, logger=logger)
                should_retry = True
            _blacklist_proxy_for_rescue(proxy_line, fail_reason)
            if strict_rescue_mode and proxy_line and _should_blacklist_proxy_on_rescue(fail_reason):
                should_retry = True
            if should_retry and attempt < attempt_limit:
                if logger:
                    logger.info("http_proxy_retry attempt=%s", attempt + 1)
                continue
            if logger and attempt >= attempt_limit:
                logger.error("http_proxy_attempts_exhausted")
            _mark_proxied_browser_state(phone_key=phone_key, success=False, reason=fail_reason, headless=headless)
            return False, fail_reason

        attempt_transport_reason: str | None = None
        try:
            proxy_used_in_attempt = True
            if logger:
                logger.info("mytelegram_proxied_browser_launch_success")
                if strict_rescue_mode and not headless:
                    logger.info("rescue_visible_browser_launch_success")
            precheck_ok, precheck_reason, precheck_ip = _run_proxied_browser_precheck(session.page, logger=logger)
            if not precheck_ok:
                attempt_transport_reason = precheck_reason or "proxy_precheck_failed"
                if strict_rescue_mode and logger:
                    logger.warning("rescue_http_proxy_precheck_failed reason=%s", attempt_transport_reason)
            else:
                if strict_rescue_mode:
                    proxy_ip = _extract_ip_candidate(precheck_ip or "")
                    host_ip = _host_public_ip_quiet()
                    if not proxy_ip or not host_ip:
                        attempt_transport_reason = "proxy_host_ip_unavailable"
                        if logger:
                            logger.warning(
                                "rescue_http_proxy_precheck_failed reason=%s proxy_ip=%s host_ip=%s",
                                attempt_transport_reason,
                                proxy_ip or "-",
                                host_ip or "-",
                            )
                    elif proxy_ip == host_ip:
                        attempt_transport_reason = "proxy_matches_host_ip"
                        if logger:
                            logger.warning(
                                "rescue_http_proxy_precheck_failed reason=%s proxy_ip=%s host_ip=%s",
                                attempt_transport_reason,
                                proxy_ip,
                                host_ip,
                            )
                    elif logger:
                        logger.info(
                            "rescue_http_proxy_precheck_passed proxy_ip=%s host_ip=%s",
                            proxy_ip,
                            host_ip,
                        )
                if attempt_transport_reason:
                    pass
                else:
                    try:
                        session.page.goto("https://my.telegram.org", wait_until="domcontentloaded", timeout=45_000)
                    except Exception as exc:
                        if logger:
                            logger.error("mytelegram_proxied_navigation_failed url=%s error=%s", "https://my.telegram.org", exc)
                        attempt_transport_reason = "proxy_navigation_failed"

                if attempt_transport_reason:
                    last_failure_reason = attempt_transport_reason
                else:
                    if not _is_logged_in_landing(session.page):
                        _main_humanized_pause(
                            log_name="main_flow_pre_phone_submit_pause",
                            min_seconds=0.25,
                            max_seconds=0.75,
                        )
                        phone_ok, phone_reason = submit_phone_number(session.page, phone_number, logger=logger)
                        if not phone_ok:
                            fail_reason = phone_reason or "phone_submit_failed"
                            _mark_proxied_browser_state(phone_key=phone_key, success=False, reason=fail_reason, headless=headless)
                            return False, fail_reason
                    if logger:
                        logger.info("mytelegram_proxied_phone_submitted")

                    if _is_mytelegram_rate_limited(session.page):
                        if logger:
                            logger.warning("mytelegram_rate_limit_detected stage=post_phone_submit")
                            logger.info("mytelegram_retry_after=300s (recommended)")
                        _mark_proxied_browser_state(
                            phone_key=phone_key,
                            success=False,
                            reason="mytelegram_rate_limited",
                            headless=headless,
                        )
                        return False, "mytelegram_rate_limited"

                    confirm_ok, confirm_reason = wait_for_confirmation_prompt(session.page, logger=logger)
                    if not confirm_ok:
                        if confirm_reason == "mytelegram_rate_limited" or _is_mytelegram_rate_limited(session.page):
                            if logger:
                                logger.warning("mytelegram_rate_limit_detected stage=confirmation_wait")
                                logger.info("mytelegram_retry_after=300s (recommended)")
                            _mark_proxied_browser_state(
                                phone_key=phone_key,
                                success=False,
                                reason="mytelegram_rate_limited",
                                headless=headless,
                            )
                            return False, "mytelegram_rate_limited"
                        fail_reason = confirm_reason or "confirmation_page_not_detected"
                        _mark_proxied_browser_state(phone_key=phone_key, success=False, reason=fail_reason, headless=headless)
                        return False, fail_reason
                    if _is_mytelegram_rate_limited(session.page):
                        if logger:
                            logger.warning("mytelegram_rate_limit_detected stage=confirmation_wait")
                            logger.info("mytelegram_retry_after=300s (recommended)")
                        _mark_proxied_browser_state(
                            phone_key=phone_key,
                            success=False,
                            reason="mytelegram_rate_limited",
                            headless=headless,
                        )
                        return False, "mytelegram_rate_limited"

                    if not _is_fresh_confirmation_prompt(session.page):
                        if logger:
                            logger.warning("mytelegram_code_fetch_aborted_no_fresh_code")
                        _mark_proxied_browser_state(
                            phone_key=phone_key,
                            success=False,
                            reason="mytelegram_no_fresh_code",
                            headless=headless,
                        )
                        return False, "mytelegram_no_fresh_code"

                    pre_fetch_reason = _pre_code_fetch_reason(session.page, stage="pre_code_fetch", logger=logger)
                    if pre_fetch_reason:
                        if pre_fetch_reason == "mytelegram_rate_limited" and logger:
                            logger.info("mytelegram_code_fetch_skipped reason=mytelegram_rate_limited")
                        _mark_proxied_browser_state(
                            phone_key=phone_key,
                            success=False,
                            reason=pre_fetch_reason,
                            headless=headless,
                        )
                        return False, pre_fetch_reason
                    if logger:
                        logger.info("mytelegram_proxied_confirmation_prompt_detected")

                    code_candidates, code_reason = _resolve_confirmation_code_candidates(
                        backend=backend,
                        instance_name=instance_name,
                        adb=adb,
                        serial=serial,
                        phone_key=phone_key,
                        mytelegram_rate_limited=_is_mytelegram_rate_limited(session.page),
                        allow_alternate_retry=False,
                        logger=logger,
                    )
                    if not code_candidates:
                        fail_reason = code_reason or "telegram_code_not_found"
                        _mark_proxied_browser_state(phone_key=phone_key, success=False, reason=fail_reason, headless=headless)
                        return False, fail_reason
                    code = code_candidates[0]
                    auth_snapshot_before_submit = _auth_page_snapshot(session.page)
                    if logger:
                        logger.info("mytelegram_proxied_code_fetched")

                    _main_humanized_pause(
                        log_name="main_flow_pre_code_submit_pause",
                        min_seconds=0.30,
                        max_seconds=0.90,
                    )
                    code_ok, submit_reason = submit_confirmation_code(session.page, code, logger=logger)
                    if not code_ok:
                        post_code_reason = _post_code_submit_abort_reason(
                            session.page,
                            baseline_snapshot=auth_snapshot_before_submit,
                            logger=logger,
                        )
                        fail_reason = post_code_reason or submit_reason or "code_submit_failed"
                        _mark_proxied_browser_state(phone_key=phone_key, success=False, reason=fail_reason, headless=headless)
                        return False, fail_reason
                    if logger:
                        logger.info("mytelegram_proxied_code_submitted")

                    settle_wait = random.uniform(8.0, 12.0)
                    if logger:
                        logger.info("mytelegram_post_code_settle_wait=%.1fs", settle_wait)
                    time.sleep(settle_wait)
                    _log_post_login_signals(session.page, logger=logger)

                    if not _is_logged_in_landing(session.page):
                        post_code_reason = _post_code_submit_abort_reason(
                            session.page,
                            baseline_snapshot=auth_snapshot_before_submit,
                            logger=logger,
                        )
                        if post_code_reason:
                            if post_code_reason == "mytelegram_no_fresh_code" and logger:
                                logger.info("mytelegram_alternate_code_retry_skipped reason=possible_stale_codes")
                            _mark_proxied_browser_state(
                                phone_key=phone_key,
                                success=False,
                                reason=post_code_reason,
                                headless=headless,
                            )
                            return False, post_code_reason
                        if len(code_candidates) > 1:
                            alternate = code_candidates[1]
                            if logger:
                                logger.info("mytelegram_code_retry_with_alternate candidate=%s", alternate)
                            alt_ok, alt_reason = submit_confirmation_code(session.page, alternate, logger=logger)
                            if not alt_ok:
                                if logger:
                                    logger.info("mytelegram_code_alternate_failed reason=%s", alt_reason or "code_submit_failed")
                                fail_reason = alt_reason or "code_submit_failed"
                                _mark_proxied_browser_state(phone_key=phone_key, success=False, reason=fail_reason, headless=headless)
                                return False, fail_reason

                            alt_settle_wait = random.uniform(8.0, 12.0)
                            if logger:
                                logger.info("mytelegram_post_code_settle_wait=%.1fs", alt_settle_wait)
                            time.sleep(alt_settle_wait)
                            _log_post_login_signals(session.page, logger=logger)
                            if _is_logged_in_landing(session.page):
                                if logger:
                                    logger.info("mytelegram_code_alternate_success")
                                _persist_confirmation_code(phone_key=phone_key, code=alternate)
                            else:
                                if logger:
                                    logger.info("mytelegram_code_alternate_failed reason=local_browser_login_not_confirmed")
                                _mark_proxied_browser_state(
                                    phone_key=phone_key,
                                    success=False,
                                    reason="local_browser_login_not_confirmed",
                                    headless=headless,
                                )
                                return False, "local_browser_login_not_confirmed"
                        else:
                            _mark_proxied_browser_state(
                                phone_key=phone_key,
                                success=False,
                                reason="local_browser_login_not_confirmed",
                                headless=headless,
                            )
                            return False, "local_browser_login_not_confirmed"

                    if not _is_logged_in_landing(session.page):
                        _mark_proxied_browser_state(
                            phone_key=phone_key,
                            success=False,
                            reason="local_browser_login_not_confirmed",
                            headless=headless,
                        )
                        return False, "local_browser_login_not_confirmed"

                _save_storage_state(session, state_path=state_path, logger=logger)
                if logger:
                    logger.info("mytelegram_proxied_login_state_preserved_for_api_retry")

                apps_ok, apps_reason = ensure_apps_page(session.page, logger=logger)
                if not apps_ok:
                    fail_reason = apps_reason or "apps_page_open_failed"
                    _mark_proxied_browser_state(phone_key=phone_key, success=False, reason=fail_reason, headless=headless)
                    return False, fail_reason
                if logger:
                    logger.info("mytelegram_proxied_apps_page_opened")

                if not _is_apps_authenticated(session.page):
                    _mark_proxied_browser_state(
                        phone_key=phone_key,
                        success=False,
                        reason="local_browser_not_logged_in",
                        headless=headless,
                    )
                    return False, "local_browser_not_logged_in"

                _main_humanized_pause(
                    log_name="main_flow_post_apps_open_pause",
                    min_seconds=0.60,
                    max_seconds=1.60,
                )
                apps_settle_wait = random.uniform(3.5, 6.5)
                if logger:
                    logger.info("headless apps settle wait started wait=%.1fs headless=%s", apps_settle_wait, headless)
                time.sleep(apps_settle_wait)
                cooldown_active, cooldown_until, cooldown_remaining = _mytelegram_cooldown_status(phone_key)
                if cooldown_active:
                    fail_reason = "mytelegram_cooldown_active"
                    last_failure_reason = fail_reason
                    if logger:
                        logger.warning(
                            "mytelegram_cooldown_active until=%s remaining_seconds=%s",
                            cooldown_until or "unknown",
                            cooldown_remaining,
                        )
                    _save_storage_state(session, state_path=state_path, logger=logger)
                    _mark_api_creation_retry_ready(
                        phone_key=phone_key,
                        reason=fail_reason,
                        creation_method="proxied_browser",
                        logger=logger,
                    )
                    _mark_proxied_browser_state(phone_key=phone_key, success=False, reason=fail_reason, headless=headless)
                    return False, fail_reason
                app_create_attempt_limit = 1 if strict_rescue_mode else 3
                if strict_rescue_mode and logger:
                    logger.info("rescue_app_create_humanized_pacing_enabled")
                    logger.info("rescue_single_app_create_attempt_enabled")
                if main_humanized_mode and logger:
                    logger.info("main_flow_app_create_humanized_pacing_enabled")

                creds_ok, creds, creds_reason = create_or_extract_app_credentials(
                    session.page,
                    logger=logger,
                    max_attempts=app_create_attempt_limit,
                    phone_key=phone_key,
                    humanized_pacing=(strict_rescue_mode or main_humanized_mode),
                )
                if logger:
                    logger.info(
                        "mytelegram_proxied_credentials_result ok=%s reason=%s url=%s",
                        creds_ok,
                        creds_reason or "none",
                        getattr(session.page, "url", "unknown"),
                    )
                if not creds_ok or not creds:
                    fail_reason = creds_reason or "api_create_failed"
                    last_failure_reason = fail_reason
                    rescue_used_proxy_reason = fail_reason
                    if strict_rescue_mode and logger:
                        logger.warning("rescue_stop_after_first_app_creation_failure reason=%s", fail_reason)
                    if fail_reason == "app_creation_server_generic_error":
                        proxy_server_error_attempts += 1
                        cooldown_until = _set_mytelegram_server_block_cooldown(phone_key, logger=logger)
                        if logger:
                            logger.warning(
                                "mytelegram_server_block_detected proxy_attempt=%s server_error_attempts=%s payload=%s cooldown_until=%s",
                                attempt,
                                proxy_server_error_attempts,
                                "ERROR",
                                cooldown_until or "unknown",
                            )
                            logger.info("mytelegram_server_block_no_retry_same_cycle")
                            logger.info("mytelegram_proxy_retry_skipped reason=server_block")
                        if proxy_line and not strict_rescue_mode:
                            try:
                                _remove_http_proxy_from_list(proxy_line, logger=logger)
                                if logger:
                                    host, port = _proxy_line_host_port(proxy_line)
                                    logger.warning(
                                        "http_proxy_removed_soft_block host=%s port=%s reason=app_creation_server_generic_error",
                                        host or "unknown",
                                        port or "unknown",
                                    )
                            except Exception as exc:
                                if logger:
                                    logger.warning("http_proxy_remove_soft_block_failed error=%s", exc)
                        _blacklist_proxy_for_rescue(proxy_line, fail_reason)
                        _save_storage_state(session, state_path=state_path, logger=logger)
                        _mark_api_creation_retry_ready(
                            phone_key=phone_key,
                            reason=fail_reason,
                            creation_method="proxied_browser",
                            logger=logger,
                        )
                        _mark_proxied_browser_state(phone_key=phone_key, success=False, reason=fail_reason, headless=headless)
                        return False, fail_reason
                    _save_storage_state(session, state_path=state_path, logger=logger)
                    _mark_api_creation_retry_ready(
                        phone_key=phone_key,
                        reason=fail_reason,
                        creation_method="proxied_browser",
                        logger=logger,
                    )
                    _mark_proxied_browser_state(phone_key=phone_key, success=False, reason=fail_reason, headless=headless)
                    return False, fail_reason
                if logger:
                    logger.info("mytelegram_proxied_credentials_extracted")

                _persist_mytelegram_success(
                    phone_key=phone_key,
                    api_id=creds["api_id"],
                    api_hash=creds["api_hash"],
                    app_title=creds["app_title"],
                    short_name=creds["short_name"],
                    creation_method="proxied_browser",
                )
                _save_storage_state(session, state_path=state_path, logger=logger)
                _mark_proxied_browser_state(phone_key=phone_key, success=True, reason=None, headless=headless)
                if proxy_line:
                    if not strict_rescue_mode:
                        try:
                            _remove_http_proxy_from_list(proxy_line, logger=logger)
                            if logger:
                                host, port = _proxy_line_host_port(proxy_line)
                                logger.info("http_proxy_removed_after_success host=%s port=%s", host, port)
                        except Exception as exc:
                            if logger:
                                logger.warning("http_proxy_remove_after_success_failed error=%s", exc)
                    else:
                        rescue_used_proxy_reason = "rescue_attempt_success"
                if logger:
                    logger.info("mytelegram_proxied_credentials_saved")
                return True, None
        finally:
            close_mytelegram_browser(session, logger=logger)
            if strict_rescue_mode and proxy_used_in_attempt and proxy_line:
                removal_reason = (
                    rescue_used_proxy_reason
                    or attempt_transport_reason
                    or last_failure_reason
                    or "rescue_attempt_finished"
                )
                host, port = _proxy_line_host_port(proxy_line)
                try:
                    _remove_http_proxy_from_list(proxy_line, logger=logger)
                    if logger:
                        logger.info(
                            "rescue_proxy_removed_after_use host=%s port=%s reason=%s",
                            host or "unknown",
                            port or "unknown",
                            removal_reason,
                        )
                except Exception as exc:
                    if logger:
                        logger.warning(
                            "rescue_proxy_remove_after_use_failed host=%s port=%s reason=%s error=%s",
                            host or "unknown",
                            port or "unknown",
                            removal_reason,
                            exc,
                        )

        should_retry = False
        if attempt_transport_reason and _should_remove_proxy_on_failure(attempt_transport_reason) and proxy_line:
            if logger:
                logger.warning("http_proxy_precheck_failed removing_proxy=%s reason=%s", proxy_line, attempt_transport_reason)
            _remove_http_proxy_from_list(proxy_line, logger=logger)
            should_retry = True
        if attempt_transport_reason and proxy_line:
            _blacklist_proxy_for_rescue(proxy_line, attempt_transport_reason)
            if strict_rescue_mode and _should_blacklist_proxy_on_rescue(attempt_transport_reason):
                should_retry = True
        if should_retry and attempt < attempt_limit:
            if logger:
                logger.info("http_proxy_retry attempt=%s", attempt + 1)
            continue

        if logger and attempt >= attempt_limit:
            logger.error("http_proxy_attempts_exhausted")
        fail_reason = attempt_transport_reason or last_failure_reason or "proxy_precheck_failed"
        if strict_rescue_mode and _is_app_creation_related_reason(fail_reason) and logger:
            logger.warning("rescue_stop_after_first_app_creation_failure reason=%s", fail_reason)
        _mark_proxied_browser_state(phone_key=phone_key, success=False, reason=fail_reason, headless=headless)
        return False, fail_reason

    if logger:
        logger.error("http_proxy_attempts_exhausted")
    final_reason = last_failure_reason or "proxy_precheck_failed"
    _mark_proxied_browser_state(phone_key=phone_key, success=False, reason=final_reason, headless=headless)
    return False, final_reason


def run_proxied_mytelegram_debug_flow(
    *,
    backend=None,
    instance_name: str | None = None,
    adb=None,
    serial: str | None = None,
    logger=None,
    preferred_proxy_line: Optional[str] = None,
) -> tuple[bool, str | None]:
    return run_proxied_mytelegram_full_flow(
        backend=backend,
        instance_name=instance_name,
        adb=adb,
        serial=serial,
        logger=logger,
        headless=False,
        preferred_proxy_line=preferred_proxy_line,
    )


def run_proxied_browser_proxy_diagnostic(
    *,
    logger=None,
    headless: bool = False,
) -> tuple[bool, str | None, dict]:
    proxy_config, proxy_reason = load_random_http_proxy(logger=logger)
    if not proxy_config:
        return False, proxy_reason or "http_proxy_load_failed", {
            "proxy_server": None,
            "results": [],
            "succeeded_urls": [],
            "failed_urls": [],
            "recommendation": "Do not retry option 6 until proxy config is fixed.",
        }

    proxy_server = str(proxy_config.get("server") or "")
    if logger:
        logger.info("proxy_diagnostic_started proxy_server=%s", proxy_server)

    session, launch_reason = launch_mytelegram_browser(
        logger=logger,
        url="about:blank",
        storage_state_path=None,
        proxy_config=proxy_config,
        headless=headless,
    )
    if not session:
        return False, launch_reason or "proxy_diagnostic_launch_failed", {
            "proxy_server": proxy_server,
            "results": [],
            "succeeded_urls": [],
            "failed_urls": list(MYTELEGRAM_PROXY_DIAGNOSTIC_URLS),
            "recommendation": "Do not retry option 6. Browser launch via proxy failed.",
        }

    results: list[dict[str, str | bool | None]] = []
    try:
        for url in MYTELEGRAM_PROXY_DIAGNOSTIC_URLS:
            if logger:
                logger.info("proxy_test_started url=%s", url)
            try:
                session.page.goto(url, wait_until="domcontentloaded", timeout=45_000)
                preview = _proxy_test_preview(session.page)
                results.append({"url": url, "ok": True, "preview": preview, "error": None})
                if logger:
                    logger.info("proxy_test_success url=%s preview=%s", url, preview)
            except Exception as exc:
                error_text = str(exc)
                results.append({"url": url, "ok": False, "preview": None, "error": error_text})
                if logger:
                    logger.error("proxy_test_failed url=%s error=%s", url, exc)
    finally:
        close_mytelegram_browser(session, logger=logger)

    succeeded_urls = [str(item.get("url")) for item in results if bool(item.get("ok"))]
    failed_urls = [str(item.get("url")) for item in results if not bool(item.get("ok"))]
    mytelegram_ok = "https://my.telegram.org" in succeeded_urls

    if mytelegram_ok:
        recommendation = "Safe to retry option 6 (proxied browser debug flow)."
    elif succeeded_urls:
        recommendation = "Proxy partially works, but keep troubleshooting HTTPS/MyTelegram before retrying option 6."
    else:
        recommendation = "Do not retry option 6. Proxy/browser path is currently failing for all targets."

    summary = {
        "proxy_server": proxy_server,
        "results": results,
        "succeeded_urls": succeeded_urls,
        "failed_urls": failed_urls,
        "recommendation": recommendation,
    }
    if logger:
        logger.info(
            "proxy_test_summary proxy_server=%s succeeded=%s failed=%s",
            proxy_server,
            succeeded_urls,
            failed_urls,
        )
    return bool(succeeded_urls), (None if succeeded_urls else "proxy_diagnostic_all_failed"), summary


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


def _run_proxied_browser_precheck(page, *, logger=None) -> tuple[bool, str | None, Optional[str]]:
    if logger:
        logger.info("mytelegram_proxied_precheck_started")

    try:
        page.goto(MYTELEGRAM_PROXY_PRECHECK_URL, wait_until="domcontentloaded", timeout=30_000)
    except Exception as exc:
        if logger:
            logger.error(
                "mytelegram_proxied_precheck_failed url=%s error=%s",
                MYTELEGRAM_PROXY_PRECHECK_URL,
                exc,
            )
        return False, "proxy_precheck_failed", None

    body_text = ""
    try:
        body_text = (page.text_content("body") or "").strip()
    except Exception:
        body_text = ""

    if not body_text:
        if logger:
            logger.error("mytelegram_proxied_precheck_body_missing url=%s", MYTELEGRAM_PROXY_PRECHECK_URL)
        return False, "proxy_ip_check_failed", None

    ip_value = _extract_ip_candidate(body_text)
    if not ip_value:
        if logger:
            logger.error(
                "mytelegram_proxied_precheck_ip_invalid url=%s response=%s",
                MYTELEGRAM_PROXY_PRECHECK_URL,
                body_text[:120],
            )
        return False, "proxy_ip_check_failed", None

    if logger:
        logger.info("mytelegram_proxied_precheck_ip=%s", ip_value)
        logger.info("mytelegram_proxied_precheck_success")
    return True, None, ip_value


def _proxy_test_preview(page, *, max_len: int = 180) -> str:
    body = ""
    title = ""
    try:
        body = (page.text_content("body") or "").strip()
    except Exception:
        body = ""
    try:
        title = (page.title() or "").strip()
    except Exception:
        title = ""
    source = body or title or str(getattr(page, "url", "") or "")
    compact = " ".join(source.split())
    if len(compact) <= max_len:
        return compact
    return compact[:max_len] + "..."


def _extract_ip_candidate(text: str) -> Optional[str]:
    if not text:
        return None
    for token in text.replace("\r", " ").replace("\n", " ").split():
        candidate = token.strip().strip("[](){}<>,;\"'")
        if not candidate:
            continue
        try:
            ipaddress.ip_address(candidate)
            return candidate
        except Exception:
            continue
    return None


def _resolve_confirmation_code(
    *,
    backend=None,
    instance_name: str | None = None,
    adb=None,
    serial: str | None = None,
    phone_key: str,
    mytelegram_rate_limited: bool = False,
    logger=None,
) -> tuple[Optional[str], Optional[str]]:
    candidates, reason = _resolve_confirmation_code_candidates(
        backend=backend,
        instance_name=instance_name,
        adb=adb,
        serial=serial,
        phone_key=phone_key,
        mytelegram_rate_limited=mytelegram_rate_limited,
        logger=logger,
    )
    if not candidates:
        return None, reason or "telegram_code_not_found"
    return candidates[0], None


def _resolve_confirmation_code_candidates(
    *,
    backend=None,
    instance_name: str | None = None,
    adb=None,
    serial: str | None = None,
    phone_key: str,
    mytelegram_rate_limited: bool = False,
    allow_alternate_retry: bool = False,
    logger=None,
) -> tuple[list[str], Optional[str]]:
    if logger:
        logger.info("mytelegram_code_source=telegram_chat")
    if mytelegram_rate_limited:
        return [], "mytelegram_rate_limited"
    codes, reason = fetch_mytelegram_login_code_candidates(
        adb=adb,
        serial=serial,
        backend=backend,
        mytelegram_rate_limited=mytelegram_rate_limited,
        allow_alternate_candidates=allow_alternate_retry,
        logger=logger,
    )
    if not codes:
        return [], reason or "telegram_code_not_found"

    valid_codes: list[str] = []
    seen: set[str] = set()
    for code in codes:
        token = (code or "").strip()
        if not token or token in seen:
            continue
        seen.add(token)
        is_valid, reject_reason = validate_mytelegram_confirmation_code(token)
        if not is_valid:
            if logger:
                logger.warning("mytelegram_code_rejected value=%s reason=%s", token, reject_reason or "invalid")
            continue
        valid_codes.append(token)

    if not valid_codes:
        return [], "telegram_code_invalid"

    _persist_confirmation_code(phone_key=phone_key, code=valid_codes[0])
    if logger:
        logger.info("mytelegram_code_saved")
        logger.info("mytelegram_confirmation_code_saved source=telegram_chat")
    _tap_back_to_dashboard_after_code_save(adb=adb, serial=serial, logger=logger)
    return valid_codes, None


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


def _page_content_lower(page) -> str:
    parts: list[str] = []
    try:
        body_text = page.text_content("body") or ""
        if body_text:
            parts.append(body_text)
    except Exception:
        pass
    try:
        html = page.content() or ""
        if html:
            parts.append(html)
    except Exception:
        pass
    compact = " ".join(" ".join(parts).split())
    return compact.lower()


def _page_text_fingerprint(page, *, limit: int = 900) -> str:
    text = ""
    try:
        text = page.text_content("body") or ""
    except Exception:
        text = _page_content_lower(page)
    compact = " ".join(str(text or "").lower().split())
    if len(compact) <= limit:
        return compact
    return compact[:limit]


def _auth_page_snapshot(page) -> tuple[str, str]:
    try:
        url = str(getattr(page, "url", "") or "").strip().lower()
    except Exception:
        url = ""
    return url, _page_text_fingerprint(page)


def _is_fresh_confirmation_prompt(page) -> bool:
    text_low = _page_content_lower(page)
    if not text_low:
        return False
    if _contains_mytelegram_rate_limit_text(text_low):
        return False
    markers = (
        "confirmation code",
        "sent via telegram",
        "we've sent the confirmation code",
        "my_password",
        "name=\"password\"",
    )
    return any(marker in text_low for marker in markers)


def _pre_code_fetch_reason(page, *, stage: str, logger=None) -> Optional[str]:
    text_low = _page_content_lower(page)
    current_url = str(getattr(page, "url", "") or "").lower()
    if ("/auth" in current_url) and _contains_mytelegram_rate_limit_text(text_low):
        if logger:
            logger.warning("mytelegram_rate_limit_detected stage=%s", stage)
            logger.info("mytelegram_retry_after=300s (recommended)")
        return "mytelegram_rate_limited"
    if _contains_mytelegram_rate_limit_text(text_low):
        if logger:
            logger.warning("mytelegram_rate_limit_detected stage=%s", stage)
            logger.info("mytelegram_retry_after=300s (recommended)")
        return "mytelegram_rate_limited"
    if not _is_fresh_confirmation_prompt(page):
        if logger:
            logger.warning("mytelegram_code_fetch_aborted_no_fresh_code")
        return "mytelegram_no_fresh_code"
    return None


def _post_code_submit_abort_reason(page, *, baseline_snapshot: tuple[str, str], logger=None) -> Optional[str]:
    text_low = _page_content_lower(page)
    if _contains_mytelegram_rate_limit_text(text_low):
        if logger:
            logger.warning("mytelegram_rate_limit_detected stage=post_code_submit")
            logger.info("mytelegram_retry_after=300s (recommended)")
        return "mytelegram_rate_limited"
    current_url, current_fingerprint = _auth_page_snapshot(page)
    baseline_url, baseline_fingerprint = baseline_snapshot
    auth_like = ("my.telegram.org/auth" in current_url) or _is_fresh_confirmation_prompt(page)
    same_auth_surface = (
        (("my.telegram.org/auth" in current_url) and ("my.telegram.org/auth" in baseline_url))
        or (current_url == baseline_url)
    )
    unchanged = (
        auth_like
        and same_auth_surface
        and current_fingerprint
        and baseline_fingerprint
        and current_fingerprint == baseline_fingerprint
    )
    if unchanged:
        if logger:
            logger.warning("mytelegram_code_fetch_aborted_no_fresh_code")
        return "mytelegram_no_fresh_code"
    return None


def _contains_mytelegram_rate_limit_text(text: str) -> bool:
    low = (text or "").lower()
    markers = (
        "sorry, too many tries",
        "please try again later",
        "too many tries",
    )
    return any(marker in low for marker in markers)


def _is_mytelegram_rate_limited(page) -> bool:
    return _contains_mytelegram_rate_limit_text(_page_content_lower(page))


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


def _mark_api_creation_retry_ready(
    *,
    phone_key: str,
    reason: str | None,
    creation_method: str,
    logger=None,
) -> None:
    update_account_record(
        phone_key,
        {
            "my_telegram": {
                "creation_method": creation_method,
                "creation_status": "api_creation_failed",
                "creation_reason": reason or "api_create_failed",
                "creation_last_attempt_at": datetime.now(timezone.utc).isoformat(),
            }
        },
    )
    if logger:
        logger.info(
            "mytelegram_api_creation_retry_ready method=%s reason=%s",
            creation_method,
            reason or "api_create_failed",
        )


def _mark_proxied_browser_state(*, phone_key: str, success: bool, reason: str | None, headless: bool) -> None:
    now = datetime.now(timezone.utc).isoformat()
    mode = "headless_full_flow" if headless else "debug_full_flow"
    patch = {
        "my_telegram": {
            "proxied_browser": {
                "full_flow_completed": bool(success),
                "full_flow_completed_at": now if success else None,
                "last_proxied_method": mode,
                "last_proxied_error": None if success else (reason or "unknown"),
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
    creation_method: str = "local_browser",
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
                "creation_method": creation_method,
                "creation_status": "success",
                "creation_reason": None,
                "creation_last_attempt_at": datetime.now(timezone.utc).isoformat(),
                "next_allowed_mytg_attempt_at": None,
                "anti_abuse": {
                    "cooldown_required": False,
                    "cooldown_case": None,
                    "cooldown_reason": None,
                    "cooldown_tier": None,
                    "cooldown_set_at": None,
                    "cooldown_seconds": None,
                    "last_success_at": datetime.now(timezone.utc).isoformat(),
                },
            }
        },
    )
