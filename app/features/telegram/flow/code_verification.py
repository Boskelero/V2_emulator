from __future__ import annotations

import time
from app.adb.client import ADBClient
from app.features.fivesim import update_account_record


def wait_for_code_screen(adb: ADBClient, serial: str | None, phone_key: str, logger=None) -> tuple[bool, str | None]:
    """
    Poll Telegram UI to classify the next page after phone submission.
    Success only when SMS/code screen detected.
    Failure on email prompt, timeout, or unknown page.
    """
    if not serial:
        return False, "No ADB serial provided"

    timeout = 40
    interval = 2.0
    email_keys = [
        "Add Email",
        "Your email",
        "Please enter your valid email address",
        "Sign in with Google",
    ]
    code_keys = [
        "Enter code",
        "Verification code",
        "Confirmation code",
        "Login code",
        "We have sent",
        "sent you a code",
        "code was sent",
        "SMS code",
        "We sent an SMS",
    ]

    end = time.time() + timeout
    while time.time() < end:
        try:
            adb.shell("uiautomator dump /sdcard/window_dump.xml", device=serial)
            xml = adb.shell("cat /sdcard/window_dump.xml", device=serial) or ""

            # Email check first
            matched_email = _match_any(xml, email_keys)
            if matched_email:
                _fail(phone_key, "email_prompt")
                if logger:
                    logger.info("classified_next_page=email_prompt via %s", matched_email)
                return False, "email_prompt"

            matched_code = _match_any(xml, code_keys)
            if matched_code:
                update_account_record(
                    phone_key,
                    {
                        "status": "CODE_WAITING",
                        "telegram": {"code_requested": True},
                    },
                )
                if logger:
                    logger.info("classified_next_page=code_waiting via %s", matched_code)
                return True, None

        except Exception as exc:
            if logger:
                logger.debug("code prompt check failed: %s", exc)
        time.sleep(interval)

    _fail(phone_key, "code_prompt_timeout")
    if logger:
        logger.info("classified_next_page=code_prompt_timeout")
    return False, "code_prompt_timeout"


def _fail(phone_key: str, reason: str) -> None:
    update_account_record(
        phone_key,
        {"status": "FAILED", "failure": {"has_failed": True, "step": reason, "reason": reason}},
    )


def _match_any(text: str, phrases: list[str]) -> str | None:
    for p in phrases:
        if p in text:
            return p
    return None
