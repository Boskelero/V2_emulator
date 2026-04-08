from __future__ import annotations

import re
import time
from typing import Tuple, Optional
from datetime import datetime, timezone

import requests

from app.features.fivesim.storage import load_current_account_record, update_account_record

FALLBACK_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119 Safari/537.36"


def run_http_fallback(*, logger=None) -> Tuple[bool, str | None]:
    """
    Manual/automatic HTTP fallback for my.telegram.org app creation.
    Returns (ok, message).
    """
    account = load_current_account_record() or {}
    phone = account.get("phone_number")
    phone_key = account.get("phone_key")
    if not phone or not phone_key:
        return False, "no_current_account"

    # Guard: if already configured, skip
    mt = account.get("my_telegram", {}) or {}
    if mt.get("configured") and mt.get("api_id") and mt.get("api_hash"):
        return True, "already_configured"

    session = requests.Session()
    session.headers.update({"User-Agent": FALLBACK_USER_AGENT})

    # Step 1: send password (requests a new code)
    try:
        resp = session.post("https://my.telegram.org/auth/send_password", data={"phone": phone}, timeout=15)
    except Exception as exc:
        if logger:
            logger.error("http_fallback_send_password_failed: %s", exc)
        return False, "send_password_failed"

    if resp.status_code != 200 or "random_hash" not in resp.text:
        if logger:
            logger.warning("http_fallback_send_password_unexpected: %s", resp.text[:200])
        _mark_status(phone_key, success=False, reason="send_password_unexpected")
        return False, "send_password_unexpected_response"

    # Extract random_hash
    m = re.search(r'"random_hash"\s*:\s*"([^"]+)"', resp.text)
    random_hash = m.group(1) if m else None
    if not random_hash:
        return False, "random_hash_missing"

    # Step 2: ask user for the code (manual to avoid repeated SMS spam)
    # Use stored code if available; otherwise prompt once
    code = None
    mt = account.get("my_telegram") or {}
    code = mt.get("confirmation_code") or account.get("sms_code")
    if not code:
        print("HTTP fallback: A new my.telegram code was sent. Please enter it here (or press Enter to abort):")
        code = input("Code: ").strip()
    if not code:
        _mark_status(phone_key, success=False, reason="code_not_provided")
        return False, "code_not_provided"

    try:
        resp_login = session.post(
            "https://my.telegram.org/auth/login",
            data={"phone": phone, "random_hash": random_hash, "password": code},
            timeout=15,
        )
    except Exception as exc:
        if logger:
            logger.error("http_fallback_login_failed: %s", exc)
        return False, "login_failed"

    if resp_login.status_code != 200 or "My Telegram" not in resp_login.text:
        if logger:
            logger.warning("http_fallback_login_unexpected: %s", resp_login.text[:200])
        _mark_status(phone_key, success=False, reason="login_unexpected_response")
        return False, "login_unexpected_response"

    # Step 3: fetch apps page
    ok, app = _get_or_create_app(session=session, logger=logger)
    if not ok or not app:
        _mark_status(phone_key, success=False, reason="app_create_failed")
        return False, "app_create_failed"

    api_id, api_hash, app_title, short_name = app
    _persist(account, phone_key, api_id, api_hash, app_title, short_name)
    if logger:
        logger.info("http_fallback_success api_id=%s app_title=%s short=%s", api_id, app_title, short_name)
    return True, "http_fallback_success"


def _get_or_create_app(*, session: requests.Session, logger=None) -> Tuple[bool, Optional[Tuple[str, str, str, str]]]:
    """
    Returns (ok, (api_id, api_hash, app_title, short_name)) or (False, None)
    """
    page_ok, api_id, api_hash, title, short = _fetch_app_page(session, logger)
    if page_ok and api_id and api_hash:
        return True, (api_id, api_hash, title or "", short or "")

    # Create new app
    title = title or f"FallbackApp{int(time.time())}"
    short = short or f"fb{int(time.time())}"
    data = {
        "app_title": title,
        "app_shortname": short,
        "app_url": "",
        "app_platform": "android",
        "app_desc": "",
    }
    try:
        resp = session.post("https://my.telegram.org/apps/create", data=data, timeout=15)
        if resp.status_code != 200:
            if logger:
                logger.warning("http_fallback_create_status: %s", resp.status_code)
            return False, None
    except Exception as exc:
        if logger:
            logger.error("http_fallback_create_exception: %s", exc)
        return False, None

    page_ok, api_id, api_hash, _, _ = _fetch_app_page(session, logger)
    if page_ok and api_id and api_hash:
        return True, (api_id, api_hash, title, short)
    return False, None


def _fetch_app_page(session: requests.Session, logger=None):
    try:
        resp = session.get("https://my.telegram.org/apps", timeout=15)
    except Exception as exc:
        if logger:
            logger.error("http_fallback_apps_get_failed: %s", exc)
        return False, None, None, None, None

    if resp.status_code != 200:
        return False, None, None, None, None
    html = resp.text
    api_id = _re_search(r"api_id\"[^>]*>\s*([0-9]+)", html)
    api_hash = _re_search(r"api_hash\"[^>]*>\s*([A-Za-z0-9]+)", html)
    title = _re_search(r"name=\"app_title\"[^>]*value=\"([^\"]*)", html)
    short = _re_search(r"name=\"app_shortname\"[^>]*value=\"([^\"]*)", html)
    return True, api_id, api_hash, title, short


def _re_search(pattern: str, text: str) -> Optional[str]:
    m = re.search(pattern, text)
    return m.group(1) if m else None


def _persist(account, phone_key: str, api_id: str, api_hash: str, app_title: str, short_name: str):
    mt = account.get("my_telegram", {}) if account else {}
    mt.update(
        {
            "app_title": app_title,
            "short_name": short_name,
            "api_id": api_id,
            "api_hash": api_hash,
            "platform": "android",
            "configured": True,
            "creation_method": "http_fallback",
            "creation_status": "success",
            "creation_reason": None,
            "creation_last_attempt_at": _utc_now(),
        }
    )
    update_account_record(phone_key, {"my_telegram": mt})


def _mark_status(phone_key: str | None, *, success: bool, reason: str | None):
    if not phone_key:
        return
    update_account_record(
        phone_key,
        {
            "my_telegram": {
                "creation_method": "http_fallback",
                "creation_status": "success" if success else "failed",
                "creation_reason": None if success else reason,
                "creation_last_attempt_at": _utc_now(),
                "configured": success,
            }
        },
    )


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()
