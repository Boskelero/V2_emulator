from __future__ import annotations

import random
import re
import time
from urllib.parse import parse_qs, urlparse
from typing import Any, Optional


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


def create_or_extract_app_credentials(page: Any, *, logger=None, max_attempts: int = 1) -> tuple[bool, Optional[dict], Optional[str]]:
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

    for attempt in range(1, max_attempts + 1):
        app_title, short_name = _generate_app_names()
        app_url = f"https://example.com/{short_name}"
        app_description = "Android client integration"
        if logger:
            logger.info("local browser app creation attempt=%s title=%s short=%s", attempt, app_title, short_name)

        if not _fill_first_visible(
            page,
            ["input[name='app_title']", "input#app_title"],
            app_title,
            logger=logger,
        ):
            return False, None, "app_title_field_missing"

        if not _fill_first_visible(
            page,
            ["input[name='app_shortname']", "input#app_shortname"],
            short_name,
            logger=logger,
        ):
            return False, None, "app_short_name_field_missing"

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
            return False, None, "app_url_field_missing"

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
            return False, None, "app_description_field_missing"

        if not _field_matches_any_selector(page, ["input[name='app_title']", "input#app_title"], app_title):
            if logger:
                logger.warning("mytelegram_app_field_verification_failed field=app_title attempt=%s", attempt)
            if attempt >= max_attempts:
                return False, None, "app_creation_form_stuck"
            continue
        if not _field_matches_any_selector(page, ["input[name='app_shortname']", "input#app_shortname"], short_name):
            if logger:
                logger.warning("mytelegram_app_field_verification_failed field=app_shortname attempt=%s", attempt)
            if attempt >= max_attempts:
                return False, None, "app_creation_form_stuck"
            continue
        if not _field_matches_any_selector(
            page,
            ["input[name='app_url']", "input#app_url", "input[name='url']", "input[type='url']"],
            app_url,
        ):
            if logger:
                logger.warning("mytelegram_app_field_verification_failed field=app_url attempt=%s", attempt)
            if attempt >= max_attempts:
                return False, None, "app_creation_form_stuck"
            continue
        if not _field_matches_any_selector(
            page,
            ["textarea[name='app_desc']", "textarea#app_desc", "textarea[name='description']", "textarea"],
            app_description,
        ):
            if logger:
                logger.warning("mytelegram_app_field_verification_failed field=app_desc attempt=%s", attempt)
            if attempt >= max_attempts:
                return False, None, "app_creation_form_stuck"
            continue

        if not _ensure_android_platform_selected(page, logger=logger):
            if logger:
                logger.warning("mytelegram_platform_android_not_confirmed attempt=%s", attempt)
            if attempt >= max_attempts:
                return False, None, "app_platform_not_selected"
            continue

        if logger:
            logger.info(
                "mytelegram_app_form_filled attempt=%s app_url=%s description_set=%s",
                attempt,
                app_url,
                bool(app_description),
            )

        clicked = _click_any(
            page,
            [
                "button:has-text('Create application')",
                "input[value='Create application']",
                "button[type='submit']",
                "input[type='submit']",
            ],
            logger=logger,
        )
        if not clicked:
            return False, None, "create_application_button_missing"

        if logger:
            logger.info("mytelegram_create_application_submit_clicked attempt=%s url=%s", attempt, _safe_page_url(page))

        submitted_fields = {
            "app_title": app_title,
            "app_shortname": short_name,
            "app_url": app_url,
            "app_platform": "android",
            "app_desc": app_description,
        }

        time.sleep(1.3)
        immediate_state = _snapshot_apps_page(page)
        validation_reason: Optional[str] = None
        if _is_creation_form_still_visible(immediate_state):
            if logger:
                logger.info("mytelegram_create_application_primary_submit_not_advanced attempt=%s", attempt)
            _fallback_submit_create_application(page, logger=logger)
        field_validation_reason = _inspect_post_submit_field_validation(
            page,
            submitted_fields=submitted_fields,
            logger=logger,
            log_submit_context=True,
        )
        if field_validation_reason:
            validation_reason = field_validation_reason

        submit_wait_deadline = time.time() + 22.0
        if logger:
            logger.info("create application extended wait active total_wait=22.0s poll_interval=1.0s")
        tick = 0
        while time.time() < submit_wait_deadline:
            tick += 1
            wait_state = _snapshot_apps_page(page)
            _log_apps_page_state(
                wait_state,
                logger=logger,
                prefix="mytelegram_apps_post_submit_wait",
                attempt=attempt,
                tick=tick,
            )

            api_id, api_hash = _extract_api_credentials(page)
            if api_id and api_hash:
                return True, {
                    "api_id": api_id,
                    "api_hash": api_hash,
                    "app_title": app_title,
                    "short_name": short_name,
                }, None

            if not validation_reason:
                validation_reason = _detect_app_creation_validation_issue(wait_state.get("text_low", ""))
            if not validation_reason:
                field_validation_reason = _inspect_post_submit_field_validation(
                    page,
                    submitted_fields=submitted_fields,
                    logger=logger if tick == 1 else None,
                    log_submit_context=False,
                )
                if field_validation_reason:
                    validation_reason = field_validation_reason
            if validation_reason:
                if logger:
                    logger.warning("mytelegram_app_creation_validation_error attempt=%s reason=%s", attempt, validation_reason)
                break
            time.sleep(1.0)

        try:
            page.reload(wait_until="domcontentloaded", timeout=25_000)
        except Exception:
            pass

        after_reload_state = _snapshot_apps_page(page)
        _log_apps_page_state(
            after_reload_state,
            logger=logger,
            prefix="mytelegram_apps_after_reload",
            attempt=attempt,
        )
        api_id, api_hash = _extract_api_credentials(page)
        if api_id and api_hash:
            return True, {
                "api_id": api_id,
                "api_hash": api_hash,
                "app_title": app_title,
                "short_name": short_name,
            }, None

        if not validation_reason:
            validation_reason = _detect_app_creation_validation_issue(after_reload_state.get("text_low", ""))
            if validation_reason and logger:
                logger.warning("mytelegram_app_creation_validation_error attempt=%s reason=%s", attempt, validation_reason)
        field_validation_reason = _inspect_post_submit_field_validation(
            page,
            submitted_fields=submitted_fields,
            logger=logger,
            log_submit_context=True,
        )
        if not validation_reason and field_validation_reason:
            validation_reason = field_validation_reason

        final_reason = "api_credentials_not_found"
        if _is_creation_form_still_visible(after_reload_state):
            final_reason = validation_reason or "app_creation_form_stuck"
        if logger:
            if bool((after_reload_state.get("markers") or {}).get("create_new_application")):
                logger.info("mytelegram_create_application_form_still_present attempt=%s", attempt)
            logger.info(
                "mytelegram_app_creation_attempt_failed attempt=%s reason=%s text_preview=%s html_preview=%s",
                attempt,
                final_reason,
                _sanitize_preview(after_reload_state.get("text", ""), limit=240),
                _sanitize_preview(after_reload_state.get("html", ""), limit=240),
            )
        if attempt >= max_attempts:
            return False, None, final_reason

    return False, None, "app_creation_form_stuck"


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


def _detect_app_creation_validation_issue(text_low: str) -> Optional[str]:
    markers = [
        ("short name has already been taken", "duplicate_short_name"),
        ("short name is already taken", "duplicate_short_name"),
        ("short name already exists", "duplicate_short_name"),
        ("invalid short name", "invalid_short_name"),
        ("short name is invalid", "invalid_short_name"),
        ("short name can only contain", "invalid_short_name"),
        ("enter a valid url", "url_invalid"),
        ("please enter a valid url", "url_invalid"),
        ("url is invalid", "url_invalid"),
        ("invalid url", "url_invalid"),
        ("url is required", "url_required"),
        ("description is required", "description_required"),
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


def _fallback_submit_create_application(page: Any, *, logger=None) -> None:
    try:
        _focus_last_description_field(page)
        page.keyboard.press("Enter")
        if logger:
            logger.info("mytelegram_create_application_fallback_submit method=enter")
    except Exception:
        pass
    try:
        submitted = bool(
            page.evaluate(
                "() => { const f = document.querySelector('form'); if (!f) return false; if (typeof f.requestSubmit === 'function') { f.requestSubmit(); return true; } f.submit(); return true; }"
            )
        )
        if logger and submitted:
            logger.info("mytelegram_create_application_fallback_submit method=form_submit")
    except Exception:
        pass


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
    ]
    a = random.choice(left)
    b = random.choice(right)
    suffix = random.randint(10, 99)
    title = f"{a.capitalize()}{b.capitalize()}{suffix}"
    short = f"{a}{b}{suffix}"
    return title[:24], short[:20]
