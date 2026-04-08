from __future__ import annotations

import time
from app.features.my_telegram.chrome_setup import ensure_chrome_ready


def wait_for_confirmation_code_message(*, adb, serial, timeout: int = 80, interval: float = 2.0, logger=None) -> tuple[bool, str | None]:
    """
    Poll the browser page for a strong confirmation-code message.
    Returns (ok, reason). ok=True only when a confirmation message is found.
    """

    confirm_keys = [
        "Confirmation code",
        "We've sent the confirmation code via Telegram",
        "A confirmation code has been sent",
        "code was sent via Telegram",
        "code has been sent via Telegram",
        "We sent a confirmation code via Telegram",
        "Code was sent via Telegram",
        "code was sent via Telegram",
    ]
    code_field_keys = [
        'resource-id="confirmation-code"',
        "confirmation-code",
        "Enter confirmation code",
        "Remember me",
        "Sign In",
    ]
    error_keys = [
        "Too many attempts",
        "Sorry, too many tries. Please try again later.",
        "Invalid phone number",
        "Something went wrong",
        "An error occurred",
    ]

    end = time.time() + timeout
    while time.time() < end:
        try:
            adb.shell("uiautomator dump /sdcard/mt_window_dump.xml", device=serial)
            xml = adb.shell("cat /sdcard/mt_window_dump.xml", device=serial) or ""
        except Exception as exc:
            if logger:
                logger.debug("uiautomator dump failed: %s", exc)
            time.sleep(interval)
            continue

        matched_error = _match_any(xml, error_keys)
        if matched_error:
            if logger:
                logger.info("my.telegram classified=error via %s", matched_error)
            reason = "too_many_tries" if "too many" in matched_error.lower() else "browser_error"
            return False, reason

        matched_confirm = _match_any(xml, confirm_keys)
        matched_field = _match_any(xml, code_field_keys)

        if matched_confirm or matched_field:
            if logger:
                logger.info("my.telegram classified=confirmation via %s", matched_confirm or matched_field)
            return True, None

        time.sleep(interval)

    if logger:
        logger.info("my.telegram confirmation code not detected within timeout")
    return False, "confirmation_timeout"


def open_and_submit_phone(url: str, phone_number: str | None, *, adb, serial, logger=None) -> tuple[bool, str | None]:
    """
    Open my.telegram.org, submit the phone number, then wait for confirmation code message.
    """
    if not adb or not serial:
        print("No ADB device available; cannot open browser.")
        return False, "no_adb"

    adb.shell(f"am start -a android.intent.action.VIEW -d {url}", device=serial)
    time.sleep(3.0)

    # Best-effort immediate tap to avoid dump hang on welcome screen.
    try:
        adb.shell("input tap 550 1595", device=serial)
        time.sleep(1.0)
    except Exception:
        pass

    # Handle Chrome onboarding if present.
    if not ensure_chrome_ready(adb=adb, serial=serial, logger=logger):
        print("ERROR: Chrome first-run screen could not be dismissed.")
        return False, "chrome_setup_failed"
    time.sleep(1.0)

    if not phone_number:
        return False, "no_phone"

    # Focus phone field, clear, type, submit.
    for tap in ("540 420", "520 520"):
        adb.shell(f"input tap {tap}", device=serial)
        time.sleep(0.2)
    adb.shell("input keyevent 61", device=serial)  # TAB forward
    time.sleep(0.2)
    for _ in range(20):
        adb.shell("input keyevent 67", device=serial)
    time.sleep(0.2)
    adb.shell(f"input text {phone_number}", device=serial)
    time.sleep(0.4)
    adb.shell("input keyevent 66", device=serial)  # submit/enter
    time.sleep(1.0)

    print("Waiting for confirmation code message...")
    ok, reason = wait_for_confirmation_code_message(adb=adb, serial=serial, logger=logger)

    if not ok:
        if reason == "too_many_tries":
            if logger:
                logger.info("my.telegram stopping due to too_many_tries")
            return ok, reason
        if logger:
            logger.info("my.telegram confirmation not detected, retrying phone submit once (reason=%s)", reason)
        # one retry
        for tap in ("540 420", "520 520"):
            adb.shell(f"input tap {tap}", device=serial)
            time.sleep(0.2)
        adb.shell("input keyevent 61", device=serial)
        time.sleep(0.2)
        for _ in range(20):
            adb.shell("input keyevent 67", device=serial)
        time.sleep(0.2)
        adb.shell(f"input text {phone_number}", device=serial)
        time.sleep(0.4)
        adb.shell("input keyevent 66", device=serial)
        time.sleep(1.0)
        ok, reason = wait_for_confirmation_code_message(adb=adb, serial=serial, logger=logger)

    if logger:
        logger.info("Opened browser to %s and submitted phone (ok=%s reason=%s)", url, ok, reason)
    return ok, reason


def _match_any(text: str, phrases: list[str]) -> str | None:
    t_low = text.lower()
    for p in phrases:
        if p.lower() in t_low:
            return p
    return None


def _store_confirmation_code(phone_key: str, code: str) -> None:
    data = load_current_account_record()
    mt = (data or {}).get("my_telegram", {}) if data else {}
    mt.update(
        {
            "confirmation_code": code,
            "confirmation_code_received": True,
            "confirmation_code_received_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    update_account_record(phone_key, {"my_telegram": mt})
