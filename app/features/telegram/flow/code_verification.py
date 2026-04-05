from __future__ import annotations

import time
from app.adb.client import ADBClient
from app.features.fivesim import update_account_record


def wait_for_code_screen(adb: ADBClient, serial: str | None, phone_key: str, logger=None) -> tuple[bool, str | None]:
    """
    Poll Telegram UI after phone submission.
    Success only when the real SMS code screen is detected.
    Fail fast on email prompt.
    Handle intermediate "tap to get code via SMS" by tapping once, then continue polling.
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
    sms_request_keys = [
        "Check your Telegram messages",
        "Tap to get a code via SMS",
        "We've sent the code to the Telegram app",
    ]
    sms_success_keys = [
        "Enter code",
        "We've sent an SMS with an activation code",
        "Didn't get the code?",
        "activation code to your phone",
        "Verification code",
        "Confirmation code",
        "Login code",
        "SMS code",
    ]

    sms_request_tapped = False
    end = time.time() + timeout

    while time.time() < end:
        try:
            adb.shell("uiautomator dump /sdcard/window_dump.xml", device=serial)
            xml = adb.shell("cat /sdcard/window_dump.xml", device=serial) or ""

            matched_email = _match_any(xml, email_keys)
            if matched_email:
                _fail(phone_key, "email_prompt")
                if logger:
                    logger.info("classified_next_page=email_prompt via %s", matched_email)
                return False, "email_prompt"

            matched_req = _match_any(xml, sms_request_keys)
            if matched_req and not sms_request_tapped:
                if logger:
                    logger.info("classified_next_page=sms_request via %s", matched_req)
                print("Telegram: requesting SMS code...")
                try:
                    adb.shell("input tap 500 1215", device=serial)
                    sms_request_tapped = True
                    update_account_record(
                        phone_key,
                        {"status": "SMS_REQUESTED", "telegram": {"code_requested": True}},
                    )
                    if logger:
                        logger.info("action=tap_sms_request")
                except Exception as exc:
                    if logger:
                        logger.warning("action=tap_sms_request_failed: %s", exc)
                time.sleep(2.0)
                continue

            matched_code = _match_any(xml, sms_success_keys)
            if matched_code:
                update_account_record(
                    phone_key,
                    {"status": "CODE_WAITING", "telegram": {"code_requested": True}},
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

