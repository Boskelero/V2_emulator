from __future__ import annotations

import random
import re
import time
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
        text = (page.content() or "").lower()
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


def create_or_extract_app_credentials(page: Any, *, logger=None, max_attempts: int = 3) -> tuple[bool, Optional[dict], Optional[str]]:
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

        _click_any(
            page,
            [
                "input#app_platform_android",
                "input[name='app_platform'][value='android']",
                "input[value='android']",
            ],
            logger=logger,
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

        time.sleep(2.0)
        api_id, api_hash = _extract_api_credentials(page)
        if api_id and api_hash:
            return True, {
                "api_id": api_id,
                "api_hash": api_hash,
                "app_title": app_title,
                "short_name": short_name,
            }, None

        # Best-effort refresh and retry on possible short-name collision.
        try:
            page.reload(wait_until="domcontentloaded", timeout=25_000)
        except Exception:
            pass

    return False, None, "api_credentials_not_found"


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
    html = page.content() or ""
    text = _strip_tags(html)

    id_patterns = [
        r"\bapi[_\s-]*id\b[^0-9]{0,30}([0-9]{5,15})",
        r"\bapp[_\s-]*api[_\s-]*id\b[^0-9]{0,30}([0-9]{5,15})",
    ]
    hash_patterns = [
        r"\bapi[_\s-]*hash\b[^a-fA-F0-9]{0,30}([a-fA-F0-9]{16,64})",
        r"\bapp[_\s-]*api[_\s-]*hash\b[^a-fA-F0-9]{0,30}([a-fA-F0-9]{16,64})",
    ]

    api_id = _first_regex(id_patterns, text)
    api_hash = _first_regex(hash_patterns, text)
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
