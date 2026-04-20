from __future__ import annotations

import random
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from typing import Any, Optional

APP_CREATION_RETRYABLE_REASONS = {
    "duplicate_short_name",
    "invalid_short_name",
    "app_creation_submit_no_navigation",
    "app_creation_submit_same_form_no_validation",
    "app_creation_ajax_no_result",
}
APP_CREATION_DEBUG_DIR = Path("data/debug/mytelegram")
STABLE_APP_URLS = [
    "https://example.com",
    "https://github.com",
    "https://www.wikipedia.org",
    "https://www.mozilla.org",
]


def submit_phone_number(page: Any, phone_number: str, *, logger=None) -> tuple[bool, Optional[str]]:
    digits = _normalize_phone(phone_number)
    if not digits:
        return False, "invalid_phone"

    if logger:
        logger.info("mytelegram_phone_submit_started")

    phone_selectors = [
        "input#my_login_phone",
        "input[name='phone']",
        "input[type='tel']",
        "input",
    ]
    if not _fill_first_visible(page, phone_selectors, f"+{digits}", logger=logger):
        return False, "phone_input_not_found"

    if not _click_any(
        page,
        [
            "button:has-text('Next')",
            "button:has-text('Sign In')",
            "button[type='submit']",
            "input[type='submit']",
        ],
        logger=logger,
    ):
        try:
            page.keyboard.press("Enter")
        except Exception:
            return False, "phone_submit_not_found"

    if logger:
        logger.info("mytelegram_phone_submit_attempted")
    return True, None


def wait_for_confirmation_prompt(page: Any, *, timeout_seconds: int = 35, logger=None) -> tuple[bool, Optional[str]]:
    end = time.time() + timeout_seconds
    while time.time() < end:
        text = _read_page_visible_text_lower(page)
        if _contains_mytelegram_rate_limit_text(text):
            if logger:
                logger.warning("mytelegram_rate_limit_detected stage=confirmation_wait")
            return False, "mytelegram_rate_limited"
        if "confirmation code" in text or "sent via telegram" in text or "we've sent the confirmation code" in text:
            if logger:
                logger.info("mytelegram_confirmation_page_detected")
            return True, None
        if _selector_visible(page, "input#my_password") or _selector_visible(page, "input[name='password']"):
            if logger:
                logger.info("mytelegram_confirmation_page_detected")
            return True, None
        time.sleep(1.0)
    return False, "confirmation_page_not_detected"


def _contains_mytelegram_rate_limit_text(text: str) -> bool:
    low = (text or "").lower()
    return (
        "sorry, too many tries" in low
        or "please try again later" in low
        or "too many tries" in low
    )


def _read_page_visible_text_lower(page: Any) -> str:
    parts: list[str] = []
    try:
        body_text = page.text_content("body") or ""
        if body_text:
            parts.append(body_text)
    except Exception:
        pass
    try:
        html_text = page.content() or ""
        if html_text:
            parts.append(_strip_tags(html_text))
    except Exception:
        pass
    combined = " ".join(" ".join(parts).split())
    return combined.lower()


def submit_confirmation_code(page: Any, code: str, *, logger=None) -> tuple[bool, Optional[str]]:
    code = (code or "").strip()
    if not code:
        return False, "empty_code"

    code_selectors = [
        "input#my_password",
        "input[name='password']",
        "input[name='code']",
        "input[type='password']",
        "input",
    ]
    if not _fill_first_visible(page, code_selectors, code, logger=logger):
        return False, "code_input_not_found"

    if logger:
        logger.info("mytelegram_paste_code")
    if not _click_any(
        page,
        [
            "button:has-text('Sign In')",
            "button:has-text('Next')",
            "button[type='submit']",
            "input[type='submit']",
        ],
        logger=logger,
    ):
        try:
            page.keyboard.press("Enter")
        except Exception:
            return False, "code_submit_not_found"
    return True, None


def ensure_apps_page(
    page: Any,
    *,
    logger=None,
    max_attempts: int = 3,
    retry_wait: float = 3.0,
) -> tuple[bool, Optional[str]]:
    last_error: Optional[str] = None
    for attempt in range(1, max_attempts + 1):
        try:
            page.goto("https://my.telegram.org/apps", wait_until="domcontentloaded", timeout=45_000)
            if logger:
                logger.info("mytelegram_apps_open_success")
            return True, None
        except Exception as exc:
            last_error = str(exc)
            if attempt < max_attempts:
                if logger:
                    logger.warning("mytelegram_apps_open_retry attempt=%s error=%s", attempt, exc)
                time.sleep(retry_wait)
                continue
            if logger:
                logger.error("apps page open failed after retries: %s", exc)
            return False, "apps_page_open_failed"
    if logger and last_error:
        logger.error("apps page open failed after retries: %s", last_error)
    return False, "apps_page_open_failed"


def create_or_extract_app_credentials(
    page: Any,
    *,
    logger=None,
    max_attempts: int = 3,
    phone_key: str | None = None,
    humanized_pacing: bool = False,
) -> tuple[bool, Optional[dict], Optional[str]]:
    initial_state = _snapshot_apps_page(page)
    _log_apps_page_state(initial_state, logger=logger, prefix="mytelegram_apps_initial_state")

    api_id, api_hash = _extract_api_credentials(page)
    if api_id and api_hash:
        existing_title = _extract_input_value(page, "input[name='app_title'], input#app_title")
        existing_short = _extract_input_value(page, "input[name='app_shortname'], input#app_shortname")
        return True, {
            "api_id": api_id,
            "api_hash": api_hash,
            "app_title": existing_title or "",
            "short_name": existing_short or "",
        }, None

    attempt_limit = max(1, int(max_attempts or 1))
    used_short_names: set[str] = set()
    last_reason: Optional[str] = None
    if humanized_pacing and logger:
        logger.info("mytelegram_app_create_humanized_pacing_enabled")

    for attempt in range(1, attempt_limit + 1):
        retry_after_server_error = attempt > 1 and last_reason == "app_creation_server_generic_error"
        if retry_after_server_error:
            _refresh_apps_page_for_retry(page, logger=logger, attempt=attempt)
        _humanized_pause(
            enabled=humanized_pacing,
            min_seconds=0.55,
            max_seconds=1.45,
            logger=logger,
            stage="before_app_form_fill",
        )
        app_title, short_name = _generate_unique_app_names(used_short_names)
        app_url = _build_app_url_for_attempt(short_name, attempt=attempt)
        app_description = "Android client integration"
        if logger:
            logger.info(
                "local browser app creation attempt=%s title=%s short=%s app_url=%s retry_after_server_error=%s",
                attempt,
                app_title,
                short_name,
                app_url,
                retry_after_server_error,
            )

        if not _fill_first_visible(
            page,
            ["input[name='app_title']", "input#app_title"],
            app_title,
            logger=logger,
        ):
            return _app_creation_failure(page, reason="app_title_field_missing", logger=logger, phone_key=phone_key)
        _humanized_pause(
            enabled=humanized_pacing,
            min_seconds=0.30,
            max_seconds=0.85,
            logger=logger,
            stage="after_app_title_fill",
        )

        if not _fill_first_visible(
            page,
            ["input[name='app_shortname']", "input#app_shortname"],
            short_name,
            logger=logger,
        ):
            return _app_creation_failure(page, reason="app_short_name_field_missing", logger=logger, phone_key=phone_key)
        _humanized_pause(
            enabled=humanized_pacing,
            min_seconds=0.30,
            max_seconds=0.90,
            logger=logger,
            stage="after_app_short_name_fill",
        )

        if not _fill_first_visible(
            page,
            [
                "input[name='app_url']",
                "input#app_url",
                "input[name='url']",
                "input[type='url']",
            ],
            app_url,
            logger=logger,
        ):
            return _app_creation_failure(page, reason="app_url_field_missing", logger=logger, phone_key=phone_key)
        _humanized_pause(
            enabled=humanized_pacing,
            min_seconds=0.35,
            max_seconds=1.00,
            logger=logger,
            stage="after_app_url_fill",
        )

        if not _fill_first_visible(
            page,
            [
                "textarea[name='app_desc']",
                "textarea#app_desc",
                "textarea[name='description']",
                "textarea",
            ],
            app_description,
            logger=logger,
        ):
            return _app_creation_failure(page, reason="app_description_field_missing", logger=logger, phone_key=phone_key)
        _humanized_pause(
            enabled=humanized_pacing,
            min_seconds=0.35,
            max_seconds=1.10,
            logger=logger,
            stage="after_app_description_fill",
        )

        if not _field_matches_any_selector(page, ["input[name='app_title']", "input#app_title"], app_title):
            if logger:
                logger.warning("mytelegram_app_field_verification_failed field=app_title attempt=%s", attempt)
            return _app_creation_failure(page, reason="app_creation_field_value_not_applied", logger=logger, phone_key=phone_key)
        if not _field_matches_any_selector(page, ["input[name='app_shortname']", "input#app_shortname"], short_name):
            if logger:
                logger.warning("mytelegram_app_field_verification_failed field=app_shortname attempt=%s", attempt)
            return _app_creation_failure(page, reason="app_creation_field_value_not_applied", logger=logger, phone_key=phone_key)
        if not _field_matches_any_selector(
            page,
            ["input[name='app_url']", "input#app_url", "input[name='url']", "input[type='url']"],
            app_url,
        ):
            if logger:
                logger.warning("mytelegram_app_field_verification_failed field=app_url attempt=%s", attempt)
            return _app_creation_failure(page, reason="app_creation_field_value_not_applied", logger=logger, phone_key=phone_key)
        if not _field_matches_any_selector(
            page,
            ["textarea[name='app_desc']", "textarea#app_desc", "textarea[name='description']", "textarea"],
            app_description,
        ):
            if logger:
                logger.warning("mytelegram_app_field_verification_failed field=app_desc attempt=%s", attempt)
            return _app_creation_failure(page, reason="app_creation_field_value_not_applied", logger=logger, phone_key=phone_key)

        if not _ensure_android_platform_selected(page, logger=logger):
            last_reason = "app_creation_submit_platform_not_applied"
            if logger:
                logger.warning("mytelegram_platform_android_not_confirmed attempt=%s", attempt)
            if attempt < attempt_limit and _is_retryable_app_creation_reason(last_reason):
                continue
            return _app_creation_failure(page, reason=last_reason, logger=logger, phone_key=phone_key)

        if logger:
            logger.info(
                "mytelegram_app_form_filled attempt=%s app_url=%s description_set=%s",
                attempt,
                app_url,
                bool(app_description),
            )

        ready, ready_reason, ready_form_state = _wait_for_create_application_button_ready(page, logger=logger)
        if not ready:
            last_reason = ready_reason or "create_application_button_missing"
            if logger:
                logger.warning("mytelegram_create_button_not_ready attempt=%s reason=%s", attempt, last_reason)
            if attempt < attempt_limit and _is_retryable_app_creation_reason(last_reason):
                continue
            return _app_creation_failure(page, reason=last_reason, logger=logger, phone_key=phone_key)
        _humanized_pause(
            enabled=humanized_pacing,
            min_seconds=1.2,
            max_seconds=2.8,
            logger=logger,
            stage="before_submit_idle",
        )

        pre_submit_form_state = ready_form_state or _inspect_create_application_form(page)
        _log_create_application_form_state(
            pre_submit_form_state,
            logger=logger,
            prefix="mytelegram_create_form_before_submit",
            attempt=attempt,
        )
        pre_submit_snapshot = _capture_create_application_submit_snapshot(page, form_state=pre_submit_form_state)
        _ensure_create_application_submit_debug_tracking(page, logger=logger)

        submitted_fields = {
            "app_title": app_title,
            "app_shortname": short_name,
            "app_url": app_url,
            "app_platform": "android",
            "app_desc": app_description,
        }
        if retry_after_server_error:
            if logger:
                logger.info("mytelegram_app_creation_retry_server_error_backoff attempt=%s sleep_seconds=0.8", attempt)
            time.sleep(0.8)

        _humanized_pause(
            enabled=humanized_pacing,
            min_seconds=2.0,
            max_seconds=4.5,
            logger=logger,
            stage="before_create_application_click",
        )
        _scroll_create_application_button_into_view(page, logger=logger)
        clicked = _click_create_application_button(page, logger=logger)
        if not clicked:
            return _app_creation_failure(page, reason="create_application_button_missing", logger=logger, phone_key=phone_key)
        if logger:
            logger.info("mytelegram_create_application_submit_clicked attempt=%s url=%s", attempt, _safe_page_url(page))

        post_submit_wait = random.uniform(1.2, 2.4) if humanized_pacing else 1.1
        if logger and humanized_pacing:
            logger.info("mytelegram_humanized_pause stage=post_submit_click sleep_seconds=%.2f", post_submit_wait)
        time.sleep(post_submit_wait)
        submit_state = _inspect_submit_progress(
            page,
            pre_submit_snapshot=pre_submit_snapshot,
            submitted_fields=submitted_fields,
            logger=logger,
            attempt=attempt,
            stage="click",
            log_submit_context=True,
        )
        if submit_state.get("credentials_ready"):
            return True, {
                "api_id": submit_state.get("api_id"),
                "api_hash": submit_state.get("api_hash"),
                "app_title": app_title,
                "short_name": short_name,
            }, None
        if str(submit_state.get("reason") or "") == "app_creation_server_generic_error":
            last_reason = "app_creation_server_generic_error"
            if logger:
                logger.info(
                    "mytelegram_app_creation_attempt_failed attempt=%s reason=%s url=%s",
                    attempt,
                    last_reason,
                    _safe_page_url(page),
                )
            return _app_creation_failure(page, reason=last_reason, logger=logger, phone_key=phone_key)

        if (
            bool(submit_state.get("same_form_visible"))
            and (not bool(submit_state.get("validation_visible")))
            and (not bool(submit_state.get("credentials_ready")))
        ):
            if logger:
                logger.info("mytelegram_create_application_js_fallback attempt=%s", attempt)
            _ensure_create_application_submit_debug_tracking(page, logger=logger)
            _humanized_pause(
                enabled=humanized_pacing,
                min_seconds=0.45,
                max_seconds=1.10,
                logger=logger,
                stage="before_js_submit_fallback",
            )
            _fallback_submit_create_application(page, logger=logger)
            post_js_wait = random.uniform(1.1, 2.0) if humanized_pacing else 1.1
            if logger and humanized_pacing:
                logger.info("mytelegram_humanized_pause stage=post_js_submit_fallback sleep_seconds=%.2f", post_js_wait)
            time.sleep(post_js_wait)
            submit_state = _inspect_submit_progress(
                page,
                pre_submit_snapshot=pre_submit_snapshot,
                submitted_fields=submitted_fields,
                logger=logger,
                attempt=attempt,
                stage="js_createApp",
                log_submit_context=True,
            )
            if submit_state.get("credentials_ready"):
                return True, {
                    "api_id": submit_state.get("api_id"),
                    "api_hash": submit_state.get("api_hash"),
                    "app_title": app_title,
                    "short_name": short_name,
                }, None
            if (
                bool(submit_state.get("same_form_visible"))
                and (not bool(submit_state.get("validation_visible")))
                and (not bool(submit_state.get("credentials_ready")))
            ):
                if logger:
                    logger.info("mytelegram_create_application_dom_click_fallback attempt=%s", attempt)
                _humanized_pause(
                    enabled=humanized_pacing,
                    min_seconds=0.45,
                    max_seconds=1.15,
                    logger=logger,
                    stage="before_dom_click_submit_fallback",
                )
                _fallback_dom_click_create_application_button(page, logger=logger)
                post_dom_wait = random.uniform(1.1, 2.0) if humanized_pacing else 1.1
                if logger and humanized_pacing:
                    logger.info("mytelegram_humanized_pause stage=post_dom_click_submit_fallback sleep_seconds=%.2f", post_dom_wait)
                time.sleep(post_dom_wait)
                submit_state = _inspect_submit_progress(
                    page,
                    pre_submit_snapshot=pre_submit_snapshot,
                    submitted_fields=submitted_fields,
                    logger=logger,
                    attempt=attempt,
                    stage="dom_click",
                    log_submit_context=True,
                )
                if submit_state.get("credentials_ready"):
                    return True, {
                        "api_id": submit_state.get("api_id"),
                        "api_hash": submit_state.get("api_hash"),
                        "app_title": app_title,
                        "short_name": short_name,
                    }, None
                if str(submit_state.get("reason") or "") == "app_creation_server_generic_error":
                    last_reason = "app_creation_server_generic_error"
                    if logger:
                        logger.info(
                            "mytelegram_app_creation_attempt_failed attempt=%s reason=%s url=%s",
                            attempt,
                            last_reason,
                            _safe_page_url(page),
                        )
                    return _app_creation_failure(page, reason=last_reason, logger=logger, phone_key=phone_key)

        if str(submit_state.get("reason") or "") == "app_creation_server_generic_error":
            last_reason = "app_creation_server_generic_error"
            if logger:
                logger.info(
                    "mytelegram_app_creation_attempt_failed attempt=%s reason=%s url=%s",
                    attempt,
                    last_reason,
                    _safe_page_url(page),
                )
            return _app_creation_failure(page, reason=last_reason, logger=logger, phone_key=phone_key)
        submit_wait_deadline = time.time() + 18.0
        tick = 0
        while time.time() < submit_wait_deadline:
            tick += 1
            if submit_state.get("credentials_ready"):
                break
            if submit_state.get("validation_visible"):
                break
            if str(submit_state.get("reason") or "") == "app_creation_server_generic_error":
                last_reason = "app_creation_server_generic_error"
                if logger:
                    logger.info(
                        "mytelegram_app_creation_attempt_failed attempt=%s reason=%s url=%s",
                        attempt,
                        last_reason,
                        _safe_page_url(page),
                    )
                return _app_creation_failure(page, reason=last_reason, logger=logger, phone_key=phone_key)
            if submit_state.get("reason") in {"app_creation_submit_button_disabled", "app_creation_submit_platform_not_applied"}:
                break
            wait_tick = random.uniform(1.0, 1.8) if humanized_pacing else 1.0
            time.sleep(wait_tick)
            submit_state = _inspect_submit_progress(
                page,
                pre_submit_snapshot=pre_submit_snapshot,
                submitted_fields=submitted_fields,
                logger=logger if tick == 1 else None,
                attempt=attempt,
                stage=f"wait_{tick}",
                log_submit_context=False,
            )
            if submit_state.get("credentials_ready"):
                break

        if submit_state.get("credentials_ready"):
            return True, {
                "api_id": submit_state.get("api_id"),
                "api_hash": submit_state.get("api_hash"),
                "app_title": app_title,
                "short_name": short_name,
            }, None

        final_form_state = _inspect_create_application_form(page)
        _log_create_application_form_state(
            final_form_state,
            logger=logger,
            prefix="mytelegram_create_form_after_submit",
            attempt=attempt,
        )
        final_reason = str(submit_state.get("reason") or "") or "app_creation_form_stuck"
        last_reason = final_reason
        if logger:
            logger.info(
                "mytelegram_app_creation_attempt_failed attempt=%s reason=%s url=%s",
                attempt,
                final_reason,
                _safe_page_url(page),
            )
        if attempt < attempt_limit and _is_retryable_app_creation_reason(final_reason):
            if logger:
                if final_reason == "app_creation_server_generic_error":
                    payload_preview = _sanitize_preview(str(submit_state.get("payload_text") or "ERROR"), limit=220) or "ERROR"
                    logger.warning("mytelegram_app_creation_server_error payload=%s", payload_preview)
                    logger.info(
                        "mytelegram_app_creation_retry_server_error attempt=%s next_attempt=%s",
                        attempt,
                        attempt + 1,
                    )
                logger.info("mytelegram_app_creation_retry attempt=%s next_attempt=%s reason=%s", attempt, attempt + 1, final_reason)
            continue
        return _app_creation_failure(page, reason=final_reason, logger=logger, phone_key=phone_key)

    return _app_creation_failure(
        page,
        reason=last_reason or "app_creation_submit_same_form_no_validation",
        logger=logger,
        phone_key=phone_key,
    )


def _normalize_phone(phone_number: str | None) -> str:
    if not phone_number:
        return ""
    return "".join(ch for ch in str(phone_number) if ch.isdigit())


def _selector_visible(page: Any, selector: str) -> bool:
    try:
        loc = page.locator(selector).first
        return bool(loc.count() > 0 and loc.is_visible())
    except Exception:
        return False


def _fill_first_visible(page: Any, selectors: list[str], value: str, *, logger=None) -> bool:
    for selector in selectors:
        try:
            loc = page.locator(selector).first
            if loc.count() <= 0:
                continue
            loc.click(timeout=1200)
            try:
                loc.fill("")
            except Exception:
                pass
            loc.fill(value)
            return True
        except Exception:
            continue
    if logger:
        logger.debug("no visible selector matched for fill: %s", selectors)
    return False


def _click_any(page: Any, selectors: list[str], *, logger=None) -> bool:
    for selector in selectors:
        try:
            loc = page.locator(selector).first
            if loc.count() <= 0:
                continue
            loc.click(timeout=1200)
            return True
        except Exception:
            continue
    if logger:
        logger.debug("no clickable selector matched: %s", selectors)
    return False


def _extract_api_credentials(page: Any) -> tuple[Optional[str], Optional[str]]:
    try:
        html = page.content() or ""
    except Exception:
        html = ""
    text = _strip_tags(html)

    id_patterns = [
        r"\bapi[_\s-]*id\b[^0-9]{0,30}([0-9]{5,15})",
        r"\bapp[_\s-]*api[_\s-]*id\b[^0-9]{0,30}([0-9]{5,15})",
        r"\bapp\s*api[_\s-]*id\s*[:=]\s*([0-9]{5,15})",
        r"\bapi\s*id\s*[:=]\s*([0-9]{5,15})",
        r"\bapp[_\s-]*api[_\s-]*id\b[^0-9]{0,120}([0-9]{5,15})",
        r"\bapi[_\s-]*id\b[^0-9]{0,120}([0-9]{5,15})",
    ]
    hash_patterns = [
        r"\bapi[_\s-]*hash\b[^a-fA-F0-9]{0,30}([a-fA-F0-9]{16,64})",
        r"\bapp[_\s-]*api[_\s-]*hash\b[^a-fA-F0-9]{0,30}([a-fA-F0-9]{16,64})",
        r"\bapp\s*api[_\s-]*hash\s*[:=]\s*([a-fA-F0-9]{16,64})",
        r"\bapi\s*hash\s*[:=]\s*([a-fA-F0-9]{16,64})",
        r"\bapp[_\s-]*api[_\s-]*hash\b[^a-fA-F0-9]{0,120}([a-fA-F0-9]{16,64})",
        r"\bapi[_\s-]*hash\b[^a-fA-F0-9]{0,120}([a-fA-F0-9]{16,64})",
    ]

    api_id = _first_regex(id_patterns, text)
    api_hash = _first_regex(hash_patterns, text)

    if not api_id:
        api_id = _extract_value_from_selectors(
            page,
            ["input[name='api_id']", "input#app_api_id"],
            pattern=r"^[0-9]{5,15}$",
        )
    if not api_hash:
        api_hash = _extract_value_from_selectors(
            page,
            ["input[name='api_hash']", "input#app_api_hash"],
            pattern=r"^[a-fA-F0-9]{16,64}$",
        )

    if not api_id or not api_hash:
        readonly_values = _collect_input_values(page, "input[readonly], input[disabled]")
        if not api_id:
            api_id = _pick_value_by_pattern(readonly_values, r"^[0-9]{5,15}$")
        if not api_hash:
            api_hash = _pick_value_by_pattern(readonly_values, r"^[a-fA-F0-9]{16,64}$")

    return api_id, api_hash


def _first_regex(patterns: list[str], text: str) -> Optional[str]:
    for pattern in patterns:
        m = re.search(pattern, text, flags=re.IGNORECASE)
        if m:
            return m.group(1)
    return None


def _extract_input_value(page: Any, selector: str) -> Optional[str]:
    try:
        loc = page.locator(selector).first
        if loc.count() <= 0:
            return None
        val = loc.input_value()
        return (val or "").strip() or None
    except Exception:
        return None


def _strip_tags(html: str) -> str:
    text = re.sub(r"<script[\s\S]*?</script>", " ", html, flags=re.IGNORECASE)
    text = re.sub(r"<style[\s\S]*?</style>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _snapshot_apps_page(page: Any) -> dict[str, Any]:
    html = ""
    try:
        html = page.content() or ""
    except Exception:
        html = ""
    html_low = html.lower()
    text = _strip_tags(html)
    return {
        "url": _safe_page_url(page),
        "html": html,
        "text": text,
        "text_low": text.lower(),
        "markers": {
            "create_new_application": "create new application" in html_low,
            "api_id": "api id" in html_low,
            "api_hash": "api hash" in html_low,
            "app_configuration": "app configuration" in html_low,
        },
    }


def _safe_page_url(page: Any) -> str:
    try:
        return str(getattr(page, "url", "") or "unknown")
    except Exception:
        return "unknown"


def _log_apps_page_state(
    state: dict[str, Any],
    *,
    logger=None,
    prefix: str,
    attempt: Optional[int] = None,
    tick: Optional[int] = None,
) -> None:
    if not logger:
        return
    markers = state.get("markers") or {}
    logger.info(
        "%s attempt=%s tick=%s url=%s create_new_application=%s api_id=%s api_hash=%s app_configuration=%s",
        prefix,
        str(attempt) if attempt is not None else "-",
        str(tick) if tick is not None else "-",
        state.get("url") or "unknown",
        bool(markers.get("create_new_application")),
        bool(markers.get("api_id")),
        bool(markers.get("api_hash")),
        bool(markers.get("app_configuration")),
    )


def _app_creation_failure(
    page: Any,
    *,
    reason: str,
    logger=None,
    phone_key: str | None = None,
) -> tuple[bool, Optional[dict], Optional[str]]:
    html_path, text_path = _dump_app_creation_debug_snapshot(
        page,
        reason=reason,
        phone_key=phone_key,
        logger=logger,
    )
    if logger:
        logger.error(
            "mytelegram_app_creation_failure reason=%s debug_html=%s debug_text=%s",
            reason,
            str(html_path or "none"),
            str(text_path or "none"),
        )
    return False, None, reason


def _dump_app_creation_debug_snapshot(
    page: Any,
    *,
    reason: str,
    phone_key: str | None = None,
    logger=None,
) -> tuple[Optional[Path], Optional[Path]]:
    APP_CREATION_DEBUG_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    phone_token = _safe_phone_key_fragment(phone_key)
    base = f"app_creation_{phone_token}_{timestamp}"
    html_path = APP_CREATION_DEBUG_DIR / f"{base}.html"
    text_path = APP_CREATION_DEBUG_DIR / f"{base}.txt"

    state = _snapshot_apps_page(page)
    form_state = _inspect_create_application_form(page)
    submit_debug = _read_create_application_submit_debug(page)
    fingerprint = _compact_text_fingerprint(state.get("text_low", ""), limit=1200)
    html_raw = str(state.get("html", "") or "")
    compact_text = _sanitize_preview(str(state.get("text", "") or ""), limit=6000)
    details = [
        f"timestamp_utc={timestamp}",
        f"reason={reason}",
        f"phone_key={phone_key or 'unknown'}",
        f"url={state.get('url') or 'unknown'}",
        f"text_fingerprint={fingerprint}",
        f"create_button_present={form_state.get('create_button_present')}",
        f"create_button_enabled={form_state.get('create_button_enabled')}",
        f"selected_platform_value={form_state.get('selected_platform_value') or ''}",
        f"app_title={form_state.get('app_title') or ''}",
        f"app_shortname={form_state.get('app_shortname') or ''}",
        f"app_url={form_state.get('app_url') or ''}",
        f"app_desc={_sanitize_preview(str(form_state.get('app_desc') or ''), limit=240)}",
        f"hash_present={form_state.get('hash_present')}",
        f"hash_value={form_state.get('hash_value') or ''}",
        f"form_action={form_state.get('form_action') or ''}",
        f"form_method={form_state.get('form_method') or ''}",
        f"validation_candidates={' | '.join(form_state.get('validation_text_candidates') or [])}",
        f"ajax_called={submit_debug.get('ajax_called')}",
        f"ajax_call_count={submit_debug.get('ajax_call_count')}",
        f"ajax_urls={' | '.join(str(x) for x in (submit_debug.get('ajax_urls') or []))}",
        f"ajax_method={submit_debug.get('ajax_method') or ''}",
        f"ajax_status={submit_debug.get('ajax_status')}",
        f"ajax_response_text={_sanitize_preview(str(submit_debug.get('ajax_response_text') or ''), limit=1200)}",
        f"ajax_success_payload={_sanitize_preview(str(submit_debug.get('ajax_success_payload') or ''), limit=1200)}",
        f"ajax_error_payload={_sanitize_preview(str(submit_debug.get('ajax_error_payload') or ''), limit=1200)}",
        f"alert_text_raw={_sanitize_preview(str(submit_debug.get('alert_text_raw') or ''), limit=1200)}",
        f"alert_text_stringified={_sanitize_preview(str(submit_debug.get('alert_text_stringified') or ''), limit=1200)}",
        f"alert_text_type={submit_debug.get('alert_text_type') or ''}",
        "",
        "text_snapshot:",
        compact_text,
    ]

    try:
        html_path.write_text(html_raw, encoding="utf-8")
    except Exception:
        html_path = None
    try:
        text_path.write_text("\n".join(details), encoding="utf-8")
    except Exception:
        text_path = None
    if logger:
        logger.info(
            "mytelegram_app_creation_debug_saved html=%s text=%s",
            str(html_path or "none"),
            str(text_path or "none"),
        )
    return html_path, text_path


def _safe_phone_key_fragment(phone_key: str | None) -> str:
    raw = str(phone_key or "").strip()
    if not raw:
        return "unknown_phone"
    cleaned = "".join(ch for ch in raw if ch.isalnum() or ch in {"-", "_"})
    return cleaned or "unknown_phone"


def _is_retryable_app_creation_reason(reason: str | None) -> bool:
    return bool(reason and reason in APP_CREATION_RETRYABLE_REASONS)


def _generate_unique_app_names(used_short_names: set[str]) -> tuple[str, str]:
    for _ in range(8):
        title, short = _generate_app_names()
        if short in used_short_names:
            continue
        used_short_names.add(short)
        return title, short
    title, short = _generate_app_names()
    used_short_names.add(short)
    return title, short


def _build_app_url_for_attempt(short_name: str, *, attempt: int) -> str:
    del short_name
    idx_base = max(0, int(attempt or 1) - 1)
    idx = (idx_base + random.randint(0, max(0, len(STABLE_APP_URLS) - 1))) % len(STABLE_APP_URLS)
    return STABLE_APP_URLS[idx]


def _refresh_apps_page_for_retry(page: Any, *, logger=None, attempt: int) -> None:
    try:
        page.goto("https://my.telegram.org/apps", wait_until="domcontentloaded", timeout=45_000)
        if logger:
            logger.info("mytelegram_app_creation_retry_refresh_apps attempt=%s", attempt)
    except Exception as exc:
        if logger:
            logger.warning("mytelegram_app_creation_retry_refresh_apps_failed attempt=%s error=%s", attempt, exc)


def _wait_for_create_application_button_ready(
    page: Any,
    *,
    logger=None,
    timeout_seconds: float = 6.0,
    poll_interval: float = 0.3,
) -> tuple[bool, Optional[str], dict[str, Any]]:
    deadline = time.time() + timeout_seconds
    last_state: dict[str, Any] = {}
    while time.time() < deadline:
        form_state = _inspect_create_application_form(page)
        last_state = form_state
        create_present = bool(form_state.get("create_button_present"))
        create_enabled = form_state.get("create_button_enabled")
        if create_present and create_enabled is True:
            return True, None, form_state
        time.sleep(poll_interval)

    create_present = bool(last_state.get("create_button_present"))
    create_enabled = last_state.get("create_button_enabled")
    if logger:
        logger.info(
            "mytelegram_create_button_ready_timeout present=%s enabled=%s",
            create_present,
            create_enabled,
        )
    if not create_present:
        return False, "create_application_button_missing", last_state
    return False, "app_creation_submit_button_disabled", last_state


def _scroll_create_application_button_into_view(page: Any, *, logger=None) -> None:
    try:
        scrolled = bool(
            page.evaluate(
                """
                () => {
                  const isVisible = (el) => !!el && !(el.offsetParent === null);
                  const candidates = Array.from(document.querySelectorAll("button, input[type='submit'], input[type='button']"));
                  for (const node of candidates) {
                    if (!isVisible(node)) continue;
                    const text = String(node.innerText || node.textContent || node.value || "").toLowerCase();
                    if (!text.includes("create application")) continue;
                    if (typeof node.scrollIntoView === "function") {
                      node.scrollIntoView({ block: "center", inline: "center" });
                    }
                    return true;
                  }
                  return false;
                }
                """
            )
        )
        if logger and scrolled:
            logger.info("mytelegram_create_button_scrolled_into_view")
    except Exception:
        if logger:
            logger.info("mytelegram_create_button_scrolled_into_view skipped=true")


def _click_create_application_button(page: Any, *, logger=None) -> bool:
    return _click_any(
        page,
        [
            "button#app_save_btn",
            "button:has-text('Create application')",
            "input[value='Create application']",
        ],
        logger=logger,
    )


def _capture_create_application_submit_snapshot(page: Any, *, form_state: dict[str, Any]) -> dict[str, Any]:
    state = _snapshot_apps_page(page)
    hash_value = str(form_state.get("hash_value") or "").strip()
    if not hash_value:
        hash_value = _extract_submit_hash_from_url(str(state.get("url") or ""))
    return {
        "url": str(state.get("url") or ""),
        "hash_value": hash_value,
        "field_values": {
            "app_title": str(form_state.get("app_title") or ""),
            "app_shortname": str(form_state.get("app_shortname") or ""),
            "app_url": str(form_state.get("app_url") or ""),
            "app_desc": str(form_state.get("app_desc") or ""),
        },
        "text_fingerprint": _compact_text_fingerprint(str(state.get("text_low") or ""), limit=1000),
    }


def _compact_text_fingerprint(text: str, *, limit: int = 1000) -> str:
    compact = " ".join(str(text or "").lower().split())
    if len(compact) <= limit:
        return compact
    return compact[:limit]


def _extract_submit_hash_from_url(url: str) -> str:
    query = parse_qs(urlparse(str(url or "")).query)
    return str((query.get("hash") or [""])[0]).strip()


def _ensure_create_application_submit_debug_tracking(page: Any, *, logger=None) -> None:
    try:
        page.evaluate(
            """
            () => {
              const w = window;
              const normalize = (v) => String(v || "").replace(/\\s+/g, " ").trim();
              const payloadString = (value) => {
                if (value === null || value === undefined) return "";
                if (typeof value === "string") return normalize(value);
                if (typeof value === "number" || typeof value === "boolean") return normalize(String(value));
                try {
                  return normalize(JSON.stringify(value));
                } catch (_) {}
                try {
                  return normalize(String(value));
                } catch (_) {}
                return "";
              };
              const dbg = w.__mytg_debug || {
                createapp_called: false,
                createapp_call_count: 0,
                ajax_called: false,
                ajax_call_count: 0,
                ajax_urls: [],
                ajax_method: "",
                ajax_status: "",
                ajax_response_text: "",
                ajax_success_payload: "",
                ajax_error_payload: "",
                ajax_text_status: "",
                ajax_error_thrown: "",
                alert_called: false,
                alert_count: 0,
                alert_text: "",
                alert_text_raw: "",
                alert_text_stringified: "",
                alert_text_type: "",
                button_loading: false,
                button_loading_changed: false,
                button_loading_count: 0,
              };
              w.__mytg_debug = dbg;

              const setDebugText = (key, value, maxLen = 3000) => {
                const text = payloadString(value);
                if (!text) return "";
                const cleaned = text.length > maxLen ? text.slice(0, maxLen) : text;
                dbg[key] = cleaned;
                return cleaned;
              };

              const markButton = () => {
                try {
                  const btn =
                    document.getElementById("app_save_btn") ||
                    document.querySelector("button#app_save_btn, button[onclick*='createApp']");
                  if (!btn) return;
                  const cls = normalize(btn.className || "").toLowerCase();
                  const loading =
                    cls.includes("loading") ||
                    cls.includes("disabled") ||
                    btn.disabled === true ||
                    btn.getAttribute("disabled") !== null ||
                    String(btn.getAttribute("aria-busy") || "").toLowerCase() === "true";
                  if (loading !== !!dbg.button_loading) {
                    dbg.button_loading_changed = true;
                    dbg.button_loading_count = Number(dbg.button_loading_count || 0) + 1;
                  }
                  dbg.button_loading = loading;
                } catch (_) {}
              };
              w.__mytg_debug_markButton = markButton;
              markButton();

              const markAjax = (url, method) => {
                const low = normalize(url).toLowerCase();
                if (!low.includes("/apps/create")) return;
                dbg.ajax_called = true;
                dbg.ajax_call_count = Number(dbg.ajax_call_count || 0) + 1;
                dbg.ajax_method = normalize(method || "GET").toUpperCase();
                if (Array.isArray(dbg.ajax_urls) && dbg.ajax_urls.length < 10) {
                  dbg.ajax_urls.push(`${dbg.ajax_method}:${normalize(url)}`);
                }
              };
              const mergeAjaxResult = (payload) => {
                const data = payload || {};
                const url = data.url || "";
                const method = data.method || "GET";
                const low = normalize(url).toLowerCase();
                if (!low.includes("/apps/create")) return;
                markAjax(url, method);
                if (data.status !== undefined && data.status !== null && String(data.status).trim() !== "") {
                  const statusNum = Number(data.status);
                  dbg.ajax_status = Number.isFinite(statusNum) ? statusNum : normalize(data.status);
                }
                setDebugText("ajax_response_text", data.responseText);
                setDebugText("ajax_success_payload", data.successPayload);
                setDebugText("ajax_error_payload", data.errorPayload);
                setDebugText("ajax_text_status", data.textStatus, 240);
                setDebugText("ajax_error_thrown", data.errorThrown, 400);
              };

              if (!w.__mytg_alert_wrapped && typeof w.alert === "function") {
                const originalAlert = w.alert.bind(w);
                w.alert = function (msg) {
                  try {
                    dbg.alert_called = true;
                    dbg.alert_count = Number(dbg.alert_count || 0) + 1;
                    dbg.alert_text_type = typeof msg;
                    let rawAlert = "";
                    if (typeof msg === "string") {
                      rawAlert = msg;
                    } else {
                      try {
                        rawAlert = JSON.stringify(msg);
                      } catch (_) {
                        try {
                          rawAlert = String(msg);
                        } catch (_) {
                          rawAlert = "";
                        }
                      }
                    }
                    dbg.alert_text_raw = String(rawAlert || "");
                    const stringified = setDebugText("alert_text_stringified", msg, 3000);
                    dbg.alert_text = stringified || normalize(msg);
                  } catch (_) {}
                  return originalAlert(msg);
                };
                w.__mytg_alert_wrapped = true;
              }

              if (!w.__mytg_createapp_wrapped && typeof w.createApp === "function") {
                const originalCreateApp = w.createApp.bind(w);
                w.createApp = function (...args) {
                  try {
                    dbg.createapp_called = true;
                    dbg.createapp_call_count = Number(dbg.createapp_call_count || 0) + 1;
                    markButton();
                  } catch (_) {}
                  return originalCreateApp(...args);
                };
                w.__mytg_createapp_wrapped = true;
              }

              if (!w.__mytg_xhr_wrapped && w.XMLHttpRequest && w.XMLHttpRequest.prototype) {
                const proto = w.XMLHttpRequest.prototype;
                if (typeof proto.open === "function" && typeof proto.send === "function") {
                  const originalOpen = proto.open;
                  const originalSend = proto.send;
                  proto.open = function (method, url, ...rest) {
                    try {
                      this.__mytg_method = method;
                      this.__mytg_url = url;
                    } catch (_) {}
                    return originalOpen.call(this, method, url, ...rest);
                  };
                  proto.send = function (...args) {
                    try {
                      markAjax(this.__mytg_url, this.__mytg_method);
                      if (!this.__mytg_debug_events_bound) {
                        this.__mytg_debug_events_bound = true;
                        this.addEventListener("loadend", () => {
                          try {
                            mergeAjaxResult({
                              url: this.__mytg_url,
                              method: this.__mytg_method,
                              status: this.status,
                              responseText: this.responseText,
                              successPayload: this.status >= 200 && this.status < 300 ? this.responseText : "",
                              errorPayload: this.status >= 400 ? this.responseText : "",
                              textStatus: this.status >= 200 && this.status < 300 ? "success" : "error",
                              errorThrown: this.status >= 400 ? (this.statusText || "http_error") : "",
                            });
                            markButton();
                          } catch (_) {}
                        });
                        this.addEventListener("error", () => {
                          try {
                            mergeAjaxResult({
                              url: this.__mytg_url,
                              method: this.__mytg_method,
                              status: this.status,
                              responseText: this.responseText,
                              errorPayload: this.responseText || this.statusText || "xhr_error",
                              textStatus: "error",
                              errorThrown: this.statusText || "xhr_error",
                            });
                            markButton();
                          } catch (_) {}
                        });
                      }
                      markButton();
                    } catch (_) {}
                    return originalSend.apply(this, args);
                  };
                  w.__mytg_xhr_wrapped = true;
                }
              }

              if (!w.__mytg_fetch_wrapped && typeof w.fetch === "function") {
                const originalFetch = w.fetch.bind(w);
                w.fetch = function (input, init) {
                  let url = "";
                  let method = "GET";
                  try {
                    if (typeof input === "string") {
                      url = input;
                    } else if (input && typeof input.url === "string") {
                      url = input.url;
                    }
                    method = (init && init.method) || (input && input.method) || "GET";
                    markAjax(url, method);
                    markButton();
                  } catch (_) {}
                  const request = originalFetch(input, init);
                  if (!request || typeof request.then !== "function") {
                    return request;
                  }
                  return request.then((response) => {
                    try {
                      const status = response && typeof response.status !== "undefined" ? response.status : "";
                      const ok = !!(response && response.ok);
                      if (response && typeof response.clone === "function") {
                        response.clone().text().then((bodyText) => {
                          try {
                            mergeAjaxResult({
                              url: url,
                              method: method,
                              status: status,
                              responseText: bodyText,
                              successPayload: ok ? bodyText : "",
                              errorPayload: ok ? "" : bodyText,
                              textStatus: ok ? "success" : "error",
                              errorThrown: ok ? "" : String((response && response.statusText) || ""),
                            });
                            markButton();
                          } catch (_) {}
                        }).catch(() => {});
                      } else {
                        mergeAjaxResult({
                          url: url,
                          method: method,
                          status: status,
                          responseText: "",
                          textStatus: ok ? "success" : "error",
                          errorThrown: ok ? "" : String((response && response.statusText) || ""),
                        });
                        markButton();
                      }
                    } catch (_) {}
                    return response;
                  }).catch((err) => {
                    try {
                      mergeAjaxResult({
                        url: url,
                        method: method,
                        responseText: "",
                        errorPayload: err,
                        textStatus: "error",
                        errorThrown: err,
                      });
                      markButton();
                    } catch (_) {}
                    throw err;
                  });
                };
                w.__mytg_fetch_wrapped = true;
              }

              if (!w.__mytg_jquery_ajax_wrapped && w.$ && typeof w.$.ajax === "function") {
                const originalAjax = w.$.ajax.bind(w.$);
                w.$.ajax = function (urlOrOptions, maybeOptions) {
                  let options = null;
                  let directUrl = "";
                  if (typeof urlOrOptions === "string") {
                    directUrl = urlOrOptions;
                    options = Object.assign({}, maybeOptions || {}, { url: directUrl });
                  } else if (urlOrOptions && typeof urlOrOptions === "object") {
                    options = Object.assign({}, urlOrOptions);
                  }
                  if (!options || typeof options !== "object") {
                    return originalAjax(urlOrOptions, maybeOptions);
                  }
                  const url = options.url || directUrl;
                  const method = (options.type || options.method) || "GET";
                  const userSuccess = typeof options.success === "function" ? options.success : null;
                  const userError = typeof options.error === "function" ? options.error : null;
                  options.success = function (data, textStatus, jqXHR) {
                    try {
                      mergeAjaxResult({
                        url: url,
                        method: method,
                        status: jqXHR && jqXHR.status,
                        responseText: jqXHR && jqXHR.responseText,
                        successPayload: data,
                        errorPayload: "",
                        textStatus: textStatus || "success",
                        errorThrown: "",
                      });
                      markButton();
                    } catch (_) {}
                    if (userSuccess) {
                      return userSuccess.apply(this, arguments);
                    }
                    return undefined;
                  };
                  options.error = function (jqXHR, textStatus, errorThrown) {
                    try {
                      mergeAjaxResult({
                        url: url,
                        method: method,
                        status: jqXHR && jqXHR.status,
                        responseText: jqXHR && jqXHR.responseText,
                        successPayload: "",
                        errorPayload: (jqXHR && jqXHR.responseText) || errorThrown || textStatus || "",
                        textStatus: textStatus || "error",
                        errorThrown: errorThrown || "",
                      });
                      markButton();
                    } catch (_) {}
                    if (userError) {
                      return userError.apply(this, arguments);
                    }
                    return undefined;
                  };
                  try {
                    markAjax(url, method);
                    markButton();
                  } catch (_) {}
                  if (typeof urlOrOptions === "string") {
                    return originalAjax(urlOrOptions, options);
                  }
                  return originalAjax(options);
                };
                w.__mytg_jquery_ajax_wrapped = true;
              }
            }
            """
        )
    except Exception:
        if logger:
            logger.info("mytelegram_submit_debug_hooks_failed")


def _read_create_application_submit_debug(page: Any) -> dict[str, Any]:
    try:
        raw = page.evaluate(
            """
            () => {
              const normalize = (v) => String(v || "").replace(/\\s+/g, " ").trim();
              const dbg = window.__mytg_debug || {};
              if (typeof window.__mytg_debug_markButton === "function") {
                try { window.__mytg_debug_markButton(); } catch (_) {}
              }
              return {
                createapp_called: !!dbg.createapp_called,
                createapp_call_count: Number(dbg.createapp_call_count || 0),
                ajax_called: !!dbg.ajax_called,
                ajax_call_count: Number(dbg.ajax_call_count || 0),
                ajax_urls: Array.isArray(dbg.ajax_urls) ? dbg.ajax_urls.slice(0, 10) : [],
                ajax_method: normalize(dbg.ajax_method || ""),
                ajax_status: dbg.ajax_status === undefined || dbg.ajax_status === null ? "" : dbg.ajax_status,
                ajax_response_text: normalize(dbg.ajax_response_text || ""),
                ajax_success_payload: normalize(dbg.ajax_success_payload || ""),
                ajax_error_payload: normalize(dbg.ajax_error_payload || ""),
                ajax_text_status: normalize(dbg.ajax_text_status || ""),
                ajax_error_thrown: normalize(dbg.ajax_error_thrown || ""),
                alert_called: !!dbg.alert_called,
                alert_count: Number(dbg.alert_count || 0),
                alert_text: normalize(dbg.alert_text || ""),
                alert_text_raw: String(dbg.alert_text_raw || ""),
                alert_text_stringified: normalize(dbg.alert_text_stringified || ""),
                alert_text_type: normalize(dbg.alert_text_type || ""),
                button_loading: !!dbg.button_loading,
                button_loading_changed: !!dbg.button_loading_changed,
                button_loading_count: Number(dbg.button_loading_count || 0),
                createapp_callable: typeof window.createApp === "function",
              };
            }
            """
        ) or {}
    except Exception:
        raw = {}
    return {
        "createapp_called": bool(raw.get("createapp_called")) if isinstance(raw, dict) else False,
        "createapp_call_count": int(raw.get("createapp_call_count") or 0) if isinstance(raw, dict) else 0,
        "ajax_called": bool(raw.get("ajax_called")) if isinstance(raw, dict) else False,
        "ajax_call_count": int(raw.get("ajax_call_count") or 0) if isinstance(raw, dict) else 0,
        "ajax_urls": list(raw.get("ajax_urls") or []) if isinstance(raw, dict) else [],
        "ajax_method": str(raw.get("ajax_method") or "") if isinstance(raw, dict) else "",
        "ajax_status": raw.get("ajax_status") if isinstance(raw, dict) else "",
        "ajax_response_text": str(raw.get("ajax_response_text") or "") if isinstance(raw, dict) else "",
        "ajax_success_payload": str(raw.get("ajax_success_payload") or "") if isinstance(raw, dict) else "",
        "ajax_error_payload": str(raw.get("ajax_error_payload") or "") if isinstance(raw, dict) else "",
        "ajax_text_status": str(raw.get("ajax_text_status") or "") if isinstance(raw, dict) else "",
        "ajax_error_thrown": str(raw.get("ajax_error_thrown") or "") if isinstance(raw, dict) else "",
        "alert_called": bool(raw.get("alert_called")) if isinstance(raw, dict) else False,
        "alert_count": int(raw.get("alert_count") or 0) if isinstance(raw, dict) else 0,
        "alert_text": str(raw.get("alert_text") or "") if isinstance(raw, dict) else "",
        "alert_text_raw": str(raw.get("alert_text_raw") or "") if isinstance(raw, dict) else "",
        "alert_text_stringified": str(raw.get("alert_text_stringified") or "") if isinstance(raw, dict) else "",
        "alert_text_type": str(raw.get("alert_text_type") or "") if isinstance(raw, dict) else "",
        "button_loading": bool(raw.get("button_loading")) if isinstance(raw, dict) else False,
        "button_loading_changed": bool(raw.get("button_loading_changed")) if isinstance(raw, dict) else False,
        "button_loading_count": int(raw.get("button_loading_count") or 0) if isinstance(raw, dict) else 0,
        "createapp_callable": bool(raw.get("createapp_callable")) if isinstance(raw, dict) else False,
    }


def _collect_submit_payload_text(submit_debug: dict[str, Any]) -> str:
    if not isinstance(submit_debug, dict):
        return ""
    candidates = [
        submit_debug.get("ajax_error_payload"),
        submit_debug.get("ajax_success_payload"),
        submit_debug.get("ajax_response_text"),
        submit_debug.get("alert_text_stringified"),
        submit_debug.get("alert_text_raw"),
        submit_debug.get("alert_text"),
    ]
    parts: list[str] = []
    seen: set[str] = set()
    for item in candidates:
        text = " ".join(str(item or "").split()).strip()
        if not text:
            continue
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        parts.append(text)
    return " | ".join(parts)


def _extract_ajax_status_code(submit_debug: dict[str, Any]) -> Optional[int]:
    if not isinstance(submit_debug, dict):
        return None
    raw = str(submit_debug.get("ajax_status") or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except Exception:
        match = re.search(r"\d+", raw)
        if not match:
            return None
        try:
            return int(match.group(0))
        except Exception:
            return None


def _is_generic_error_token(raw: Any) -> bool:
    text = " ".join(str(raw or "").split()).strip()
    if not text:
        return False
    while len(text) >= 2 and ((text.startswith('"') and text.endswith('"')) or (text.startswith("'") and text.endswith("'"))):
        text = text[1:-1].strip()
    return text.lower() == "error"


def _extract_generic_server_error_payload(submit_debug: dict[str, Any]) -> str:
    if not isinstance(submit_debug, dict):
        return ""
    candidates = [
        submit_debug.get("ajax_success_payload"),
        submit_debug.get("ajax_response_text"),
        submit_debug.get("alert_text"),
        submit_debug.get("alert_text_stringified"),
        submit_debug.get("alert_text_raw"),
    ]
    for item in candidates:
        if _is_generic_error_token(item):
            return " ".join(str(item or "").split()).strip()
    return ""


def _is_generic_server_error_submit_debug(submit_debug: dict[str, Any]) -> bool:
    if not isinstance(submit_debug, dict):
        return False
    if not bool(submit_debug.get("ajax_called")):
        return False
    if _extract_ajax_status_code(submit_debug) != 200:
        return False
    return bool(_extract_generic_server_error_payload(submit_debug))


def _inspect_submit_progress(
    page: Any,
    *,
    pre_submit_snapshot: dict[str, Any],
    submitted_fields: dict[str, str],
    logger=None,
    attempt: int,
    stage: str,
    log_submit_context: bool,
) -> dict[str, Any]:
    post_state = _snapshot_apps_page(page)
    post_form = _inspect_create_application_form(page)
    submit_debug = _read_create_application_submit_debug(page)
    api_id, api_hash = _extract_api_credentials(page)
    credentials_ready = bool(api_id and api_hash)

    validation_reason = _inspect_post_submit_field_validation(
        page,
        submitted_fields=submitted_fields,
        logger=logger if log_submit_context else None,
        log_submit_context=log_submit_context,
    )
    if not validation_reason:
        validation_reason = _detect_app_creation_validation_issue(post_state.get("text_low", ""))
    validation_candidates = []
    for raw_candidate in (post_form.get("validation_text_candidates") or []):
        text = str(raw_candidate or "").strip()
        if not text:
            continue
        if _is_static_shortname_helper_text(text.lower()):
            continue
        validation_candidates.append(text)
    payload_text = _collect_submit_payload_text(submit_debug)
    payload_reason = _detect_app_creation_validation_issue(payload_text.lower()) if payload_text else None
    if payload_reason and (not validation_reason or validation_reason == "field_validation_error"):
        validation_reason = payload_reason
    if not validation_reason and validation_candidates:
        validation_reason = _detect_app_creation_validation_issue(" ".join(validation_candidates).lower())
    first_visible_validation = _first_visible_validation_signal(page)
    validation_visible = bool(validation_reason or validation_candidates or first_visible_validation)

    current_url = str(post_state.get("url") or "")
    current_hash = str(post_form.get("hash_value") or "").strip()
    if not current_hash:
        current_hash = _extract_submit_hash_from_url(current_url)
    url_changed = current_url != str(pre_submit_snapshot.get("url") or "")
    hash_changed = current_hash != str(pre_submit_snapshot.get("hash_value") or "")
    text_fingerprint = _compact_text_fingerprint(str(post_state.get("text_low") or ""), limit=1000)
    fingerprint_changed = text_fingerprint != str(pre_submit_snapshot.get("text_fingerprint") or "")

    fields_still_present = _fields_still_present(page)
    same_form_visible = _is_creation_form_still_visible(post_state)
    app_configuration_visible = bool((post_state.get("markers") or {}).get("app_configuration"))
    reason = _classify_submit_failure_reason(
        credentials_ready=credentials_ready,
        validation_reason=validation_reason,
        validation_visible=validation_visible,
        form_state=post_form,
        same_form_visible=same_form_visible,
        fields_still_present=fields_still_present,
        url_changed=url_changed,
        hash_changed=hash_changed,
        platform_selected=_is_android_platform_selected(page),
        submit_debug=submit_debug,
        app_configuration_visible=app_configuration_visible,
        payload_text=payload_text,
        payload_reason=payload_reason,
    )

    if logger:
        logger.info(
            "mytelegram_submit_debug stage=%s createApp_called=%s ajax_called=%s ajax_method=%s ajax_status=%s alert_text=%s button_loading=%s button_loading_changed=%s",
            stage,
            bool(submit_debug.get("createapp_called")),
            bool(submit_debug.get("ajax_called")),
            _sanitize_preview(str(submit_debug.get("ajax_method") or ""), limit=20),
            _sanitize_preview(str(submit_debug.get("ajax_status") or ""), limit=40),
            _sanitize_preview(str(submit_debug.get("alert_text") or ""), limit=220),
            bool(submit_debug.get("button_loading")),
            bool(submit_debug.get("button_loading_changed")),
        )
        if reason == "app_creation_server_generic_error":
            generic_payload = _extract_generic_server_error_payload(submit_debug) or "ERROR"
            logger.warning("mytelegram_app_creation_server_error payload=%s", _sanitize_preview(generic_payload, limit=220))
        if submit_debug.get("ajax_called"):
            logger.info(
                "mytelegram_ajax_result stage=%s url=%s method=%s status=%s success_payload=%s error_payload=%s response_text=%s text_status=%s error_thrown=%s",
                stage,
                _sanitize_preview(" | ".join(str(x) for x in (submit_debug.get("ajax_urls") or [])), limit=300),
                _sanitize_preview(str(submit_debug.get("ajax_method") or ""), limit=20),
                _sanitize_preview(str(submit_debug.get("ajax_status") or ""), limit=40),
                _sanitize_preview(str(submit_debug.get("ajax_success_payload") or ""), limit=320),
                _sanitize_preview(str(submit_debug.get("ajax_error_payload") or ""), limit=320),
                _sanitize_preview(str(submit_debug.get("ajax_response_text") or ""), limit=320),
                _sanitize_preview(str(submit_debug.get("ajax_text_status") or ""), limit=60),
                _sanitize_preview(str(submit_debug.get("ajax_error_thrown") or ""), limit=120),
            )
        if submit_debug.get("alert_called") or submit_debug.get("alert_text_stringified"):
            logger.info(
                "mytelegram_alert_result stage=%s raw=%s stringified=%s type=%s",
                stage,
                _sanitize_preview(str(submit_debug.get("alert_text_raw") or ""), limit=320),
                _sanitize_preview(str(submit_debug.get("alert_text_stringified") or ""), limit=320),
                _sanitize_preview(str(submit_debug.get("alert_text_type") or ""), limit=40),
            )
        logger.info(
            "mytelegram_submit_compare attempt=%s stage=%s url_changed=%s hash_changed=%s fingerprint_changed=%s credentials=%s app_configuration=%s validation_visible=%s validation_reason=%s fields_still_present=%s same_form=%s reason=%s",
            attempt,
            stage,
            url_changed,
            hash_changed,
            fingerprint_changed,
            credentials_ready,
            app_configuration_visible,
            validation_visible,
            validation_reason or "none",
            fields_still_present,
            same_form_visible,
            reason or "none",
        )
    return {
        "api_id": api_id,
        "api_hash": api_hash,
        "credentials_ready": credentials_ready,
        "validation_reason": validation_reason,
        "validation_visible": validation_visible,
        "same_form_visible": same_form_visible,
        "fields_still_present": fields_still_present,
        "url_changed": url_changed,
        "hash_changed": hash_changed,
        "submit_debug": submit_debug,
        "payload_text": payload_text,
        "payload_reason": payload_reason,
        "reason": reason,
    }


def _classify_submit_failure_reason(
    *,
    credentials_ready: bool,
    validation_reason: str | None,
    validation_visible: bool,
    form_state: dict[str, Any],
    same_form_visible: bool,
    fields_still_present: bool,
    url_changed: bool,
    hash_changed: bool,
    platform_selected: bool,
    submit_debug: dict[str, Any],
    app_configuration_visible: bool,
    payload_text: str,
    payload_reason: str | None,
) -> Optional[str]:
    if credentials_ready:
        return None
    if app_configuration_visible:
        return "api_credentials_not_found"
    if _is_generic_server_error_submit_debug(submit_debug):
        return "app_creation_server_generic_error"
    if payload_reason:
        return payload_reason
    if validation_reason:
        return validation_reason
    payload_present = bool(" ".join(str(payload_text or "").split()).strip())
    if payload_present:
        return "app_creation_validation_unknown_with_payload"
    selected_platform_value = str(form_state.get("selected_platform_value") or "")
    if same_form_visible and not (_platform_value_is_android(selected_platform_value) or platform_selected):
        return "app_creation_submit_platform_not_applied"
    if same_form_visible and bool(form_state.get("create_button_present")) and form_state.get("create_button_enabled") is False:
        return "app_creation_submit_button_disabled"
    ajax_called = bool(submit_debug.get("ajax_called"))
    if same_form_visible and fields_still_present and not validation_visible:
        if ajax_called and payload_present:
            return "app_creation_validation_unknown_with_payload"
        if ajax_called:
            return "app_creation_ajax_no_result"
        if not url_changed and not hash_changed:
            return "app_creation_submit_same_form_no_validation"
        if not url_changed:
            return "app_creation_submit_no_navigation"
        return "app_creation_submit_same_form_no_validation"
    if same_form_visible and not validation_visible:
        return "app_creation_submit_no_navigation"
    return "api_credentials_not_found"


def _platform_value_is_android(value: str) -> bool:
    low = str(value or "").strip().lower()
    if not low:
        return False
    return ("android" in low) or (low == "app_platform_android")


def _fields_still_present(page: Any) -> bool:
    selectors = _app_creation_field_selectors()
    required = ("app_title", "app_shortname", "app_url", "app_desc")
    for field in required:
        if not _first_present_selector(page, selectors.get(field, [])):
            return False
    return True


def _log_create_application_form_state(
    state: dict[str, Any],
    *,
    logger=None,
    prefix: str,
    attempt: Optional[int] = None,
) -> None:
    if not logger:
        return
    validation = state.get("validation_text_candidates") or []
    validation_preview = " | ".join(_sanitize_preview(str(v or ""), limit=100) for v in validation[:4])
    logger.info(
        "%s attempt=%s create_button_present=%s create_button_enabled=%s selected_platform_value=%s app_title=%s app_shortname=%s app_url=%s app_desc=%s hash_present=%s hash_value=%s form_action=%s form_method=%s validation_candidates=%s",
        prefix,
        str(attempt) if attempt is not None else "-",
        bool(state.get("create_button_present")),
        state.get("create_button_enabled"),
        _sanitize_preview(str(state.get("selected_platform_value") or ""), limit=80),
        _sanitize_preview(str(state.get("app_title") or ""), limit=80),
        _sanitize_preview(str(state.get("app_shortname") or ""), limit=80),
        _sanitize_preview(str(state.get("app_url") or ""), limit=120),
        _sanitize_preview(str(state.get("app_desc") or ""), limit=120),
        bool(state.get("hash_present")),
        _sanitize_preview(str(state.get("hash_value") or ""), limit=120),
        _sanitize_preview(str(state.get("form_action") or ""), limit=180),
        _sanitize_preview(str(state.get("form_method") or ""), limit=40),
        validation_preview,
    )


def _inspect_create_application_form(page: Any) -> dict[str, Any]:
    try:
        raw = page.evaluate(
            """
            () => {
              const normalize = (v) => String(v || "").replace(/\\s+/g, " ").trim();
              const isVisible = (el) => !!el && !(el.offsetParent === null);
              const bySelector = (selectors) => {
                for (const sel of selectors) {
                  const el = document.querySelector(sel);
                  if (!el) continue;
                  const val = normalize(el.value || el.getAttribute("value") || "");
                  return val;
                }
                return "";
              };
              const findCreateButton = () => {
                const candidates = Array.from(document.querySelectorAll("button, input[type='submit'], input[type='button']"));
                for (const node of candidates) {
                  if (!isVisible(node)) continue;
                  const text = normalize(node.innerText || node.textContent || node.value || "").toLowerCase();
                  if (text.includes("create application")) {
                    return node;
                  }
                }
                return null;
              };
              const createButton = findCreateButton();
              const form = createButton ? (createButton.form || createButton.closest("form")) : document.querySelector("form");
              const selectedPlatform =
                document.querySelector("input[name='app_platform']:checked") ||
                document.querySelector("input#app_platform_android:checked") ||
                document.querySelector("input[value='android']:checked");
              const platformValue = selectedPlatform
                ? normalize(selectedPlatform.value || selectedPlatform.id || selectedPlatform.getAttribute("data-value") || "")
                : "";
              let hashInput =
                (form ? form.querySelector("input[name='hash'], input#hash, input[type='hidden'][name*='hash']") : null) ||
                document.querySelector("input[name='hash'], input#hash, input[type='hidden'][name*='hash']");
              const hashValue = hashInput ? normalize(hashInput.value || hashInput.getAttribute("value") || "") : "";
              const createEnabled = createButton
                ? !(createButton.disabled || createButton.getAttribute("disabled") !== null || String(createButton.getAttribute("aria-disabled") || "").toLowerCase() === "true")
                : null;

              const validationSelectors = [
                ".text-danger",
                ".help-block",
                ".alert",
                ".alert-danger",
                ".has-error",
                "[class*='error']",
                "[class*='invalid']",
                "[class*='danger']"
              ];
              const candidates = [];
              const seen = new Set();
              for (const sel of validationSelectors) {
                const nodes = Array.from(document.querySelectorAll(sel));
                for (const node of nodes) {
                  if (!isVisible(node)) continue;
                  const txt = normalize(node.innerText || node.textContent || "");
                  if (!txt) continue;
                  const key = txt.toLowerCase();
                  if (seen.has(key)) continue;
                  seen.add(key);
                  candidates.push(txt);
                  if (candidates.length >= 12) break;
                }
                if (candidates.length >= 12) break;
              }
              return {
                create_button_present: !!createButton,
                create_button_enabled: createEnabled,
                selected_platform_value: platformValue,
                app_title: bySelector(["input[name='app_title']", "input#app_title"]),
                app_shortname: bySelector(["input[name='app_shortname']", "input#app_shortname"]),
                app_url: bySelector(["input[name='app_url']", "input#app_url", "input[name='url']", "input[type='url']"]),
                app_desc: bySelector(["textarea[name='app_desc']", "textarea#app_desc", "textarea[name='description']", "textarea"]),
                hash_present: !!hashInput,
                hash_value: hashValue,
                form_action: normalize(form ? (form.getAttribute("action") || form.action || "") : ""),
                form_method: normalize(form ? (form.getAttribute("method") || form.method || "") : ""),
                validation_text_candidates: candidates,
              };
            }
            """
        ) or {}
    except Exception:
        raw = {}
    validation_raw = raw.get("validation_text_candidates") if isinstance(raw, dict) else []
    validation_candidates: list[str] = []
    if isinstance(validation_raw, list):
        for item in validation_raw:
            text = " ".join(str(item or "").split()).strip()
            if text:
                validation_candidates.append(text)
    return {
        "create_button_present": bool(raw.get("create_button_present")) if isinstance(raw, dict) else False,
        "create_button_enabled": raw.get("create_button_enabled") if isinstance(raw, dict) else None,
        "selected_platform_value": str(raw.get("selected_platform_value") or "") if isinstance(raw, dict) else "",
        "app_title": str(raw.get("app_title") or "") if isinstance(raw, dict) else "",
        "app_shortname": str(raw.get("app_shortname") or "") if isinstance(raw, dict) else "",
        "app_url": str(raw.get("app_url") or "") if isinstance(raw, dict) else "",
        "app_desc": str(raw.get("app_desc") or "") if isinstance(raw, dict) else "",
        "hash_present": bool(raw.get("hash_present")) if isinstance(raw, dict) else False,
        "hash_value": str(raw.get("hash_value") or "") if isinstance(raw, dict) else "",
        "form_action": str(raw.get("form_action") or "") if isinstance(raw, dict) else "",
        "form_method": str(raw.get("form_method") or "") if isinstance(raw, dict) else "",
        "validation_text_candidates": validation_candidates,
    }


def _detect_app_creation_validation_issue(text_low: str) -> Optional[str]:
    markers = [
        ("short name has already been taken", "duplicate_short_name"),
        ("short name is already taken", "duplicate_short_name"),
        ("short name already exists", "duplicate_short_name"),
        ("short_name has already been taken", "duplicate_short_name"),
        ("invalid short name", "invalid_short_name"),
        ("short name is invalid", "invalid_short_name"),
        ("short name can only contain", "invalid_short_name"),
        ("short_name is invalid", "invalid_short_name"),
        ("short name should", "invalid_short_name"),
        ("enter a valid url", "url_invalid"),
        ("please enter a valid url", "url_invalid"),
        ("url is invalid", "url_invalid"),
        ("invalid url", "url_invalid"),
        ("url is required", "url_required"),
        ("description is required", "description_required"),
        ("invalid description", "description_invalid"),
        ("description is invalid", "description_invalid"),
        ("title is required", "title_required"),
        ("app title is required", "title_required"),
        ("invalid title", "title_invalid"),
        ("title is invalid", "title_invalid"),
        ("platform is required", "platform_required"),
        ("select platform", "platform_required"),
        ("choose platform", "platform_required"),
        ("this field is required", "field_validation_error"),
        ("field required", "field_validation_error"),
        ("please fill out this field", "field_validation_error"),
    ]
    lowered = (text_low or "").lower()
    for phrase, reason in markers:
        if phrase in lowered:
            return reason
    if "short name" in lowered and "already" in lowered:
        return "duplicate_short_name"
    if "short name" in lowered and "invalid" in lowered:
        return "invalid_short_name"
    if "url" in lowered and "enter" in lowered and "valid" in lowered:
        return "url_invalid"
    if "url" in lowered and "invalid" in lowered:
        return "url_invalid"
    if "url" in lowered and "required" in lowered:
        return "url_required"
    if "description" in lowered and "required" in lowered:
        return "description_required"
    if "description" in lowered and "invalid" in lowered:
        return "description_invalid"
    if "title" in lowered and "required" in lowered:
        return "title_required"
    if "title" in lowered and "invalid" in lowered:
        return "title_invalid"
    if "platform" in lowered and ("required" in lowered or "select" in lowered or "choose" in lowered):
        return "platform_required"
    if "required" in lowered or "invalid" in lowered:
        return "field_validation_error"
    return None


def _ensure_android_platform_selected(page: Any, *, logger=None) -> bool:
    input_selectors = [
        "input#app_platform_android",
        "input[name='app_platform'][value='android']",
        "input[value='android']",
    ]
    label_selectors = [
        "label[for='app_platform_android']",
        "label:has-text('Android')",
    ]

    clicked_input = _click_any(page, input_selectors, logger=logger)
    if _is_android_platform_selected(page):
        return True

    clicked_label = _click_any(page, label_selectors, logger=logger)
    if _is_android_platform_selected(page):
        return True

    if logger and (clicked_input or clicked_label):
        logger.info("mytelegram_platform_android_click_attempted verification=failed")
    return False


def _fallback_submit_create_application(page: Any, *, logger=None) -> bool:
    try:
        _ensure_create_application_submit_debug_tracking(page, logger=logger)
        result = page.evaluate(
            """
            () => {
              const callable = typeof window.createApp === "function";
              if (!callable) return { called: false, callable: false, error: "" };
              try {
                window.createApp();
                return { called: true, callable: true, error: "" };
              } catch (err) {
                return { called: false, callable: true, error: String(err || "") };
              }
            }
            """
        ) or {}
        submitted = bool(result.get("called")) if isinstance(result, dict) else False
        callable = bool(result.get("callable")) if isinstance(result, dict) else False
        error_text = str(result.get("error") or "") if isinstance(result, dict) else ""
        if logger:
            logger.info(
                "mytelegram_create_application_fallback_submit method=js_createApp submitted=%s callable=%s error=%s",
                submitted,
                callable,
                _sanitize_preview(error_text, limit=180),
            )
        return submitted
    except Exception:
        return False


def _fallback_dom_click_create_application_button(page: Any, *, logger=None) -> bool:
    try:
        clicked = bool(
            page.evaluate(
                """
                () => {
                  const isVisible = (el) => !!el && !(el.offsetParent === null);
                  const btn =
                    document.getElementById("app_save_btn") ||
                    document.querySelector("button#app_save_btn, button[onclick*='createApp']");
                  if (btn && isVisible(btn) && typeof btn.click === "function") {
                    btn.click();
                    return true;
                  }
                  return false;
                }
                """
            )
        )
        if logger:
            logger.info("mytelegram_create_application_fallback_submit method=dom_click clicked=%s", clicked)
        return clicked
    except Exception:
        return False


def _focus_last_description_field(page: Any) -> None:
    selectors = [
        "textarea[name='app_desc']",
        "textarea#app_desc",
        "textarea[name='description']",
        "textarea",
    ]
    for selector in selectors:
        try:
            loc = page.locator(selector).first
            if loc.count() <= 0:
                continue
            loc.click(timeout=1200)
            return
        except Exception:
            continue


def _extract_validation_feedback(page: Any, *, max_items: int = 10) -> str:
    selectors = [
        ".help-block",
        ".error",
        ".text-danger",
        ".alert",
        "input[name='app_title'] ~ .help-block",
        "input[name='app_shortname'] ~ .help-block",
        "input[name='app_url'] ~ .help-block",
        "textarea[name='app_desc'] ~ .help-block",
    ]
    found: list[str] = []
    seen: set[str] = set()
    for selector in selectors:
        try:
            loc = page.locator(selector)
            count = min(loc.count(), max_items)
        except Exception:
            continue
        for idx in range(count):
            try:
                txt = (loc.nth(idx).text_content() or "").strip()
            except Exception:
                txt = ""
            if not txt:
                continue
            clean = " ".join(txt.split())
            key = clean.lower()
            if key in seen:
                continue
            seen.add(key)
            found.append(clean)
    return " | ".join(found)


def _inspect_post_submit_field_validation(
    page: Any,
    *,
    submitted_fields: dict[str, str],
    logger=None,
    log_submit_context: bool = False,
) -> Optional[str]:
    current_url = _safe_page_url(page)
    query = parse_qs(urlparse(current_url).query)
    has_submit_query = any(
        key in query for key in ("app_title", "app_shortname", "app_url", "app_platform", "app_desc")
    )
    explicit_validation_found = False
    if logger and log_submit_context and has_submit_query:
        logger.info("mytelegram_post_submit_return_url url=%s", current_url)
        logger.info("mytelegram_post_submit_detected proof=query_params")

    survival = _submitted_field_survival(page, submitted_fields=submitted_fields)
    if logger and log_submit_context and has_submit_query:
        logger.info(
            "mytelegram_post_submit_field_survival app_title=%s app_shortname=%s app_url=%s app_platform=%s app_desc=%s",
            survival.get("app_title"),
            survival.get("app_shortname"),
            survival.get("app_url"),
            survival.get("app_platform"),
            survival.get("app_desc"),
        )

    field_messages: dict[str, str] = {}
    wrapper_error_fields: list[str] = []
    for field, selectors in _app_creation_field_selectors().items():
        context = _extract_field_context_near_selector(page, selectors)
        label_context = _extract_field_context_by_label(page, field=field)
        merged_snippets = list(context.get("snippets") or []) + list(label_context.get("snippets") or [])
        merged_wrapper_has_error = bool(context.get("wrapper_has_error")) or bool(label_context.get("wrapper_has_error"))
        merged_wrapper_class = " ".join(
            part
            for part in (str(context.get("wrapper_class") or ""), str(label_context.get("wrapper_class") or ""))
            if part
        ).strip()
        merged_context = {
            "wrapper_has_error": merged_wrapper_has_error,
            "wrapper_class": merged_wrapper_class,
            "snippets": merged_snippets,
        }
        block_text = str(label_context.get("block_text") or "")
        if logger and has_submit_query and block_text:
            logger.info("mytelegram_field_block_text field=%s text=%s", field, _sanitize_preview(block_text, limit=320))
        wrapper_has_error = bool(context.get("wrapper_has_error"))
        if merged_wrapper_has_error:
            wrapper_has_error = True
        wrapper_class = merged_wrapper_class or str(context.get("wrapper_class") or "")
        if wrapper_has_error:
            wrapper_error_fields.append(field)
        if logger and log_submit_context and has_submit_query:
            logger.info(
                "mytelegram_field_wrapper_state field=%s wrapper_error=%s wrapper_class=%s",
                field,
                wrapper_has_error,
                _sanitize_preview(wrapper_class, limit=120),
            )

        message = _pick_field_validation_message(field, merged_context)
        if message:
            field_messages[field] = message
            explicit_validation_found = True
            if logger:
                logger.info("mytelegram_field_validation field=%s text=%s", field, _sanitize_preview(message, limit=220))

    if logger and log_submit_context and has_submit_query and wrapper_error_fields:
        logger.info("mytelegram_field_wrapper_error_fields fields=%s", wrapper_error_fields)

    if logger and has_submit_query:
        first_visible = _first_visible_validation_signal(page)
        if first_visible:
            explicit_validation_found = True
            logger.info("mytelegram_first_visible_validation text=%s", _sanitize_preview(first_visible, limit=260))

    reason = _derive_validation_reason_from_field_messages(field_messages)
    if logger and has_submit_query and not explicit_validation_found:
        diagnostics = _post_submit_form_diagnostics(page, current_url=current_url)
        logger.info(
            "mytelegram_post_submit_form_state hash_present_after_submit=%s create_button_enabled=%s selected_platform_value=%s",
            diagnostics.get("hash_present_after_submit"),
            diagnostics.get("create_button_enabled"),
            _sanitize_preview(str(diagnostics.get("selected_platform_value") or ""), limit=120),
        )
    if not reason and wrapper_error_fields:
        return "app_creation_validation_unknown"
    return reason


def _app_creation_field_selectors() -> dict[str, list[str]]:
    return {
        "app_title": ["input[name='app_title']", "input#app_title"],
        "app_shortname": ["input[name='app_shortname']", "input#app_shortname"],
        "app_url": ["input[name='app_url']", "input#app_url", "input[name='url']", "input[type='url']"],
        "app_platform": [
            "input#app_platform_android",
            "input[name='app_platform'][value='android']",
            "input[value='android']",
        ],
        "app_desc": ["textarea[name='app_desc']", "textarea#app_desc", "textarea[name='description']", "textarea"],
    }


def _submitted_field_survival(page: Any, *, submitted_fields: dict[str, str]) -> dict[str, bool]:
    selectors = _app_creation_field_selectors()
    return {
        "app_title": _field_matches_any_selector(page, selectors["app_title"], submitted_fields.get("app_title", "")),
        "app_shortname": _field_matches_any_selector(page, selectors["app_shortname"], submitted_fields.get("app_shortname", "")),
        "app_url": _field_matches_any_selector(page, selectors["app_url"], submitted_fields.get("app_url", "")),
        "app_platform": _is_android_platform_selected(page),
        "app_desc": _field_matches_any_selector(page, selectors["app_desc"], submitted_fields.get("app_desc", "")),
    }


def _extract_field_context_near_selector(page: Any, selectors: list[str]) -> dict[str, Any]:
    selector = _first_present_selector(page, selectors)
    if not selector:
        return {"wrapper_class": "", "wrapper_has_error": False, "snippets": []}
    try:
        raw = page.evaluate(
            """
            (sel) => {
              const el = document.querySelector(sel);
              if (!el) return { wrapper_class: "", wrapper_has_error: false, snippets: [] };
              const normalize = (v) => String(v || "").replace(/\\s+/g, " ").trim();
              const errRe = /(error|invalid|danger|alert)/i;
              const signalRe = /(error|invalid|danger|alert|help|note)/i;
              const snippets = [];
              const add = (text, cls, source) => {
                const t = normalize(text);
                if (!t) return;
                snippets.push({ text: t, cls: String(cls || ""), source: source });
              };

              const wrapper = el.closest(".form-group, .control-group, .row, .field, .form-row, .input-group, td, tr, li, div");
              const wrapperClass = wrapper ? String(wrapper.className || "") : "";
              const wrapperHasError = errRe.test(wrapperClass);

              if (wrapper) {
                const nodes = wrapper.querySelectorAll("[class]");
                for (let i = 0; i < nodes.length && i < 40; i++) {
                  const node = nodes[i];
                  const cls = String(node.className || "");
                  if (!signalRe.test(cls)) continue;
                  add(node.innerText || node.textContent || "", cls, "wrapper_node");
                }
                add(wrapper.innerText || wrapper.textContent || "", wrapperClass, "wrapper_text");
              }

              let sib = el.nextElementSibling;
              for (let i = 0; sib && i < 6; i++) {
                add(sib.innerText || sib.textContent || "", sib.className || "", "next_sibling");
                sib = sib.nextElementSibling;
              }

              let parent = el.parentElement;
              for (let i = 0; parent && i < 3; i++) {
                add(parent.innerText || parent.textContent || "", parent.className || "", "parent");
                parent = parent.parentElement;
              }

              return { wrapper_class: wrapperClass, wrapper_has_error: wrapperHasError, snippets: snippets };
            }
            """,
            selector,
        ) or {}
    except Exception:
        raw = {}
    snippets = raw.get("snippets") if isinstance(raw, dict) else []
    if not isinstance(snippets, list):
        snippets = []
    return {
        "wrapper_class": str(raw.get("wrapper_class") or "") if isinstance(raw, dict) else "",
        "wrapper_has_error": bool(raw.get("wrapper_has_error")) if isinstance(raw, dict) else False,
        "snippets": snippets,
    }


def _extract_field_context_by_label(page: Any, *, field: str) -> dict[str, Any]:
    labels = _field_label_hints(field)
    if not labels:
        return {"wrapper_class": "", "wrapper_has_error": False, "snippets": [], "block_text": ""}
    try:
        raw = page.evaluate(
            """
            (labels) => {
              const normalize = (v) => String(v || "").replace(/\\s+/g, " ").trim();
              const fieldLabels = Array.isArray(labels) ? labels.map((v) => normalize(v).toLowerCase()).filter(Boolean) : [];
              const errRe = /(error|invalid|danger|alert|has-error)/i;
              const signalRe = /(error|invalid|danger|alert|help|note|has-error)/i;
              const isVisible = (el) => !!el && !(el.offsetParent === null);
              const snippets = [];
              const add = (text, cls, source) => {
                const t = normalize(text);
                if (!t) return;
                snippets.push({ text: t, cls: String(cls || ""), source: source });
              };

              let targetLabel = null;
              const labelNodes = Array.from(document.querySelectorAll("label, .control-label, .form-label, th, dt, strong"));
              for (const node of labelNodes) {
                if (!isVisible(node)) continue;
                const txt = normalize(node.innerText || node.textContent || "").toLowerCase();
                if (!txt) continue;
                if (fieldLabels.some((hint) => txt.includes(hint))) {
                  targetLabel = node;
                  break;
                }
              }
              if (!targetLabel) return { wrapper_class: "", wrapper_has_error: false, snippets: [], block_text: "" };

              const wrapper = targetLabel.closest(".form-group, .control-group, .row, .field, .form-row, .input-group, table, tr, td, li, div");
              const wrapperClass = wrapper ? String(wrapper.className || "") : "";
              const wrapperHasError = errRe.test(wrapperClass);
              const blockText = normalize((wrapper || targetLabel).innerText || (wrapper || targetLabel).textContent || "");
              add(blockText, wrapperClass, "label_wrapper_text");

              const scope = wrapper || targetLabel.parentElement || targetLabel;
              if (scope) {
                const nodes = scope.querySelectorAll("[class]");
                for (let i = 0; i < nodes.length && i < 60; i++) {
                  const node = nodes[i];
                  if (!isVisible(node)) continue;
                  const cls = String(node.className || "");
                  if (!signalRe.test(cls)) continue;
                  add(node.innerText || node.textContent || "", cls, "label_wrapper_node");
                }
              }
              return { wrapper_class: wrapperClass, wrapper_has_error: wrapperHasError, snippets: snippets, block_text: blockText };
            }
            """,
            labels,
        ) or {}
    except Exception:
        raw = {}
    snippets = raw.get("snippets") if isinstance(raw, dict) else []
    if not isinstance(snippets, list):
        snippets = []
    return {
        "wrapper_class": str(raw.get("wrapper_class") or "") if isinstance(raw, dict) else "",
        "wrapper_has_error": bool(raw.get("wrapper_has_error")) if isinstance(raw, dict) else False,
        "snippets": snippets,
        "block_text": str(raw.get("block_text") or "") if isinstance(raw, dict) else "",
    }


def _field_label_hints(field: str) -> list[str]:
    mapping = {
        "app_title": ["app title"],
        "app_shortname": ["short name", "app shortname"],
        "app_url": ["url", "app url"],
        "app_platform": ["platform", "app platform"],
        "app_desc": ["description", "app description"],
    }
    return mapping.get(field, [])


def _first_visible_validation_signal(page: Any) -> Optional[str]:
    try:
        text = page.evaluate(
            """
            () => {
              const normalize = (v) => String(v || "").replace(/\\s+/g, " ").trim();
              const isVisible = (el) => !!el && !(el.offsetParent === null);
              const helperOnly = (t) => {
                const low = normalize(t).toLowerCase();
                return low.includes("alphanumeric") && low.includes("5-32") && low.includes("characters");
              };
              const looksValidation = (t) => {
                const low = normalize(t).toLowerCase();
                if (!low || helperOnly(low)) return false;
                if (/(required|invalid|already|taken|exists|must|please|enter|select|choose|error|not valid)/i.test(low)) return true;
                if (/short name|app title|url|platform|description/i.test(low) && /(must|can only|allowed|format|length|between)/i.test(low)) return true;
                return false;
              };

              const selectors = [
                ".text-danger",
                ".help-block",
                ".alert",
                ".alert-danger",
                ".has-error",
                "[class*='error']",
                "[class*='invalid']",
                "[class*='danger']"
              ];
              for (const sel of selectors) {
                const nodes = Array.from(document.querySelectorAll(sel));
                for (const node of nodes) {
                  if (!isVisible(node)) continue;
                  const txt = normalize(node.innerText || node.textContent || "");
                  if (looksValidation(txt)) return txt;
                }
              }
              return "";
            }
            """
        )
    except Exception:
        return None
    text = " ".join(str(text or "").split()).strip()
    return text or None


def _post_submit_form_diagnostics(page: Any, *, current_url: str) -> dict[str, Any]:
    query = parse_qs(urlparse(current_url).query)
    url_hash = (query.get("hash") or [""])[0]
    try:
        raw = page.evaluate(
            """
            () => {
              const createSelectors = ["button[type='submit']", "input[type='submit']", "button", "input[value]"];
              let createButton = null;
              for (const selector of createSelectors) {
                const nodes = Array.from(document.querySelectorAll(selector));
                for (const node of nodes) {
                  const txt = String((node.innerText || node.textContent || node.value || "")).toLowerCase();
                  if (txt.includes("create application")) {
                    createButton = node;
                    break;
                  }
                }
                if (createButton) {
                  break;
                }
              }
              const selectedPlatform =
                document.querySelector("input[name='app_platform']:checked") ||
                document.querySelector("input#app_platform_android:checked") ||
                document.querySelector("input[value='android']:checked");
              const platformValue = selectedPlatform
                ? String(selectedPlatform.value || selectedPlatform.id || selectedPlatform.getAttribute("data-value") || "checked")
                : "";
              const hashInput = document.querySelector("input[name='hash'], input#hash");
              const hashValue = hashInput ? String(hashInput.value || "").trim() : "";
              const createEnabled = createButton
                ? !(createButton.disabled || createButton.getAttribute("disabled") !== null || String(createButton.getAttribute("aria-disabled") || "").toLowerCase() === "true")
                : null;
              return {
                hash_input_present: hashInput ? true : false,
                hash_input_value: hashValue,
                create_button_enabled: createEnabled,
                selected_platform_value: platformValue,
              };
            }
            """
        ) or {}
    except Exception:
        raw = {}
    hash_input_value = str(raw.get("hash_input_value") or "") if isinstance(raw, dict) else ""
    hash_present_after_submit = bool(url_hash or hash_input_value)
    return {
        "hash_present_after_submit": hash_present_after_submit,
        "create_button_enabled": raw.get("create_button_enabled") if isinstance(raw, dict) else None,
        "selected_platform_value": str(raw.get("selected_platform_value") or "") if isinstance(raw, dict) else "",
    }


def _first_present_selector(page: Any, selectors: list[str]) -> Optional[str]:
    for selector in selectors:
        try:
            if page.locator(selector).count() > 0:
                return selector
        except Exception:
            continue
    return None


def _pick_field_validation_message(field: str, context: dict[str, Any]) -> Optional[str]:
    snippets = context.get("snippets") or []
    wrapper_has_error = bool(context.get("wrapper_has_error"))
    best_text: Optional[str] = None
    best_score = -1
    seen: set[str] = set()

    for item in snippets:
        if not isinstance(item, dict):
            continue
        text = " ".join(str(item.get("text") or "").split()).strip()
        if not text:
            continue
        text_low = text.lower()
        cls_low = str(item.get("cls") or "").lower()
        source = str(item.get("source") or "")
        if text_low in seen:
            continue
        seen.add(text_low)

        class_is_error = _is_error_class_name(cls_low) or (wrapper_has_error and source in {"wrapper_text", "parent"})
        if _is_static_shortname_helper_text(text_low) and not class_is_error:
            continue
        if not class_is_error and not _looks_like_validation_text(text_low, field):
            continue

        score = 0
        if class_is_error:
            score += 120
        if source in {"next_sibling", "wrapper_node"}:
            score += 25
        if any(k in text_low for k in ("required", "invalid", "already", "taken", "exists", "must", "enter", "error")):
            score += 40
        if any(h in text_low for h in _field_hints(field)):
            score += 15
        if len(text) > 240:
            score -= 20

        if score > best_score:
            best_score = score
            best_text = text

    return best_text


def _is_static_shortname_helper_text(text_low: str) -> bool:
    return "alphanumeric" in text_low and "5-32" in text_low and "characters" in text_low


def _is_error_class_name(class_name_low: str) -> bool:
    return any(token in class_name_low for token in ("error", "invalid", "danger", "alert"))


def _looks_like_validation_text(text_low: str, field: str) -> bool:
    keywords = (
        "required",
        "invalid",
        "already",
        "taken",
        "exists",
        "must",
        "please",
        "enter",
        "select",
        "choose",
        "error",
        "not valid",
    )
    if any(keyword in text_low for keyword in keywords):
        return True
    detail_markers = (
        "must",
        "should",
        "can only",
        "allowed",
        "characters",
        "length",
        "between",
        "format",
        "alphanumeric",
    )
    if any(hint in text_low for hint in _field_hints(field)) and any(marker in text_low for marker in detail_markers):
        return True
    return False


def _field_hints(field: str) -> tuple[str, ...]:
    mapping = {
        "app_title": ("app title", "title"),
        "app_shortname": ("app shortname", "short name", "shortname"),
        "app_url": ("app url", "url"),
        "app_platform": ("app platform", "platform", "android"),
        "app_desc": ("app description", "description", "desc"),
    }
    return mapping.get(field, ())


def _derive_validation_reason_from_field_messages(field_messages: dict[str, str]) -> Optional[str]:
    for field, message in field_messages.items():
        text_low = (message or "").lower()
        if field == "app_shortname":
            if any(k in text_low for k in ("already", "taken", "exists")):
                return "duplicate_short_name"
            if "invalid" in text_low or _is_static_shortname_helper_text(text_low):
                return "invalid_short_name"
        if field == "app_url":
            if "required" in text_low:
                return "url_required"
            if "invalid" in text_low or "valid url" in text_low:
                return "url_invalid"
        if field == "app_desc":
            if "required" in text_low:
                return "description_required"
            if "invalid" in text_low:
                return "description_invalid"
        if field == "app_title":
            if "required" in text_low:
                return "title_required"
            if "invalid" in text_low:
                return "title_invalid"
        if field == "app_platform":
            if "required" in text_low or "select" in text_low or "choose" in text_low:
                return "platform_required"

    joined = " ".join((text or "").lower() for text in field_messages.values())
    if "required" in joined:
        return "field_validation_error"
    if "invalid" in joined:
        return "field_validation_error"
    return None


def _is_creation_form_still_visible(state: dict[str, Any]) -> bool:
    markers = state.get("markers") or {}
    text_low = state.get("text_low", "")
    if bool(markers.get("api_id")) and bool(markers.get("api_hash")):
        return False
    return bool(markers.get("create_new_application")) or ("app title" in text_low and "short name" in text_low)


def _field_matches_any_selector(page: Any, selectors: list[str], expected: str) -> bool:
    expected_norm = " ".join((expected or "").strip().split()).lower()
    if not expected_norm:
        return False
    for selector in selectors:
        actual = _extract_input_value(page, selector)
        if actual is None:
            continue
        actual_norm = " ".join((actual or "").strip().split()).lower()
        if actual_norm == expected_norm:
            return True
    return False


def _is_android_platform_selected(page: Any) -> bool:
    checked_selectors = [
        "input#app_platform_android:checked",
        "input[name='app_platform'][value='android']:checked",
        "input[value='android']:checked",
    ]
    for selector in checked_selectors:
        try:
            if page.locator(selector).count() > 0:
                return True
        except Exception:
            continue

    selectors = [
        "input#app_platform_android",
        "input[name='app_platform'][value='android']",
        "input[value='android']",
    ]
    for selector in selectors:
        try:
            loc = page.locator(selector).first
            if loc.count() <= 0:
                continue
            try:
                if loc.is_checked():
                    return True
            except Exception:
                pass
            try:
                if loc.get_attribute("checked") is not None:
                    return True
            except Exception:
                pass
            try:
                aria_checked = (loc.get_attribute("aria-checked") or "").lower()
                if aria_checked == "true":
                    return True
            except Exception:
                pass
        except Exception:
            continue
    return False


def _collect_input_values(page: Any, selector: str, *, max_items: int = 30) -> list[str]:
    values: list[str] = []
    try:
        loc = page.locator(selector)
        count = min(loc.count(), max_items)
    except Exception:
        return values
    for idx in range(count):
        try:
            item = loc.nth(idx)
            value = ""
            try:
                value = item.input_value() or ""
            except Exception:
                value = item.get_attribute("value") or ""
            value = value.strip()
            if value:
                values.append(value)
        except Exception:
            continue
    return values


def _pick_value_by_pattern(values: list[str], pattern: str) -> Optional[str]:
    for value in values:
        if re.fullmatch(pattern, value):
            return value
    return None


def _extract_value_from_selectors(page: Any, selectors: list[str], *, pattern: str) -> Optional[str]:
    for selector in selectors:
        values = _collect_input_values(page, selector)
        picked = _pick_value_by_pattern(values, pattern)
        if picked:
            return picked
    return None


def _sanitize_preview(raw: str, *, limit: int = 240) -> str:
    cleaned = re.sub(r"\s+", " ", str(raw or "")).strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit] + "..."


def _generate_app_names() -> tuple[str, str]:
    left = [
        "nova",
        "signal",
        "delta",
        "orbit",
        "lunar",
        "atlas",
        "vector",
        "pulse",
        "aurora",
        "cinder",
        "ember",
        "zenith",
        "apex",
        "rift",
        "stride",
        "vivid",
    ]
    middle = [
        "core",
        "node",
        "flow",
        "sync",
        "loop",
        "beam",
        "stack",
        "mesh",
        "spark",
        "wave",
    ]
    right = [
        "forge",
        "haven",
        "bridge",
        "trace",
        "grid",
        "relay",
        "scope",
        "link",
        "vault",
        "pilot",
        "dock",
        "nexus",
    ]
    a = random.choice(left)
    m = random.choice(middle)
    b = random.choice(right)
    token = "".join(random.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(random.randint(3, 5)))

    title_variants = [
        f"{a.capitalize()} {b.capitalize()}",
        f"{a.capitalize()} {m.capitalize()}",
        f"{a.capitalize()} {m.capitalize()} {b.capitalize()}",
        f"{a.capitalize()} {b.capitalize()} App",
    ]
    title = random.choice(title_variants)
    title = re.sub(r"\s+", " ", title).strip()

    short_variants = [
        f"{a}{b}{token}",
        f"{a}{m}{b}{token[:3]}",
        f"{a[:4]}{b[:4]}{token}{random.randint(10, 99)}",
        f"{a}{b}{random.randint(100, 9999)}",
    ]
    short = "".join(ch for ch in random.choice(short_variants).lower() if ch.isalnum())
    if len(short) < 5:
        short = f"{short}app{random.randint(10, 99)}"
    return title[:24], short[:20]


def _humanized_pause(
    *,
    enabled: bool,
    min_seconds: float,
    max_seconds: float,
    logger=None,
    stage: str,
) -> None:
    if not enabled:
        return
    wait_seconds = random.uniform(min_seconds, max_seconds)
    if logger:
        logger.info("mytelegram_humanized_pause stage=%s sleep_seconds=%.2f", stage, wait_seconds)
    time.sleep(wait_seconds)
