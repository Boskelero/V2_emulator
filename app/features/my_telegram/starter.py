from __future__ import annotations

import time

from .chrome_setup import ensure_chrome_ready

def start_page_stub(*, logger=None):
    if logger:
        logger.info("my.telegram start page stub invoked")
    # Placeholder for future automation


def wait_for_confirmation_code_message(*, adb, serial, timeout: int = 40, interval: float = 2.0, logger=None) -> tuple[bool, str | None]:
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
        if matched_confirm:
            if logger:
                logger.info("my.telegram classified=confirmation via %s", matched_confirm)
            return True, None

        time.sleep(interval)

    if logger:
        logger.info("my.telegram confirmation code not detected within timeout")
    return False, "confirmation_timeout"


def enter_confirmation_code(*, adb, serial, code: str, logger=None) -> bool:
    """Focus the confirmation code field on my.telegram.org and type the code."""
    if not serial:
        return False
    try:
        # Tap center-ish where the code field typically appears, then type.
        adb.shell("input tap 540 780", device=serial)
        time.sleep(0.3)
        adb.shell(f"input text {code}", device=serial)
        time.sleep(0.2)
        # Optional: submit with Enter.
        adb.shell("input keyevent 66", device=serial)
        if logger:
            logger.info("Entered confirmation code into my.telegram")
        return True
    except Exception as exc:
        if logger:
            logger.warning("Failed to enter confirmation code: %s", exc)
        return False


def open_and_submit_phone(url: str, phone_number: str | None, *, adb, serial, logger=None) -> tuple[bool, str | None]:
    """
    Best-effort: open my.telegram.org, submit the phone number, then wait for confirmation code message.
    Kept here to keep controller thin.
    """
    if not adb or not serial:
        print("No ADB device available; cannot open browser.")
        return False, "no_adb"

    adb.shell(f"am start -a android.intent.action.VIEW -d {url}", device=serial)
    time.sleep(2.0)

    # Best-effort immediate onboarding tap to avoid dump hang on welcome screen.
    try:
        adb.shell("input tap 550 1595", device=serial)
        time.sleep(1.0)
    except Exception:
        pass

    # Handle Chrome onboarding if present.
    if not ensure_chrome_ready(adb=adb, serial=serial, logger=logger):
        print("ERROR: Chrome first-run screen could not be dismissed.")
        return False, "chrome_setup_failed"

    if not phone_number:
        return False, "no_phone"

    # Focus phone field: tap a couple of likely spots, then TAB.
    for tap in ("540 420", "520 520"):
        adb.shell(f"input tap {tap}", device=serial)
        time.sleep(0.2)
    adb.shell("input keyevent 61", device=serial)  # TAB forward
    time.sleep(0.2)
    adb.shell(f"input text {phone_number}", device=serial)
    time.sleep(0.2)
    adb.shell("input keyevent 66", device=serial)  # submit/enter

    print("Waiting for confirmation code message...")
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
