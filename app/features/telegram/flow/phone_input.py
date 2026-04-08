from __future__ import annotations

import time
from app.adb.client import ADBClient
from app.features.fivesim import (
    FiveSimService,
    load_fivesim_config,
    create_account_record,
    upsert_order,
)
from app.features.telegram.config import load_telegram_config
from app.jobs.service import load_current_job_record


def enter_phone_number(adb: ADBClient, serial: str | None, logger=None):
    """
    Buy a 5sim number, create the account record, and submit the phone number.
    Returns (success, err, phone_key, order_id).
    """
    if not serial:
        return False, "No ADB serial provided", None, None

    cfg = load_fivesim_config()
    svc = FiveSimService(cfg)
    try:
        num = svc.get_number()
    except Exception as exc:
        msg = _short_error(exc)
        if logger:
            logger.error("5sim buy failed: %s", msg)
        return False, f"5sim error: {msg}", None, None

    # 2) Create/update account record
    current_job = load_current_job_record() or {}
    job_id = current_job.get("id")
    session_type = (current_job.get("session_type") or "pyrogram") if current_job else "pyrogram"

    tg_pkg = load_telegram_config().package

    record_path = create_account_record(
        phone_number=num.phone_number,
        order_id=num.order_id or "unknown-order",
        proxy_line=None,
        package=tg_pkg,
        country=num.country or cfg.default_country,
        service=num.product or cfg.default_product,
        operator=num.operator or cfg.default_operator,
        price=num.price,
        status=num.status or "NUMBER_RESERVED",
        job_id=job_id,
        session_type=session_type,
        runtime_name=None,
        preserve=None,
        partial_reason=None,
        final_status=None,
    )
    phone_key = num.phone_number.lstrip("+")
    upsert_order(
        num  # type: ignore[arg-type]
    )  # structural compat: FiveSimNumber shares needed fields
    print(f"5sim number: {num.phone_number}")
    print(f"Account record created: {record_path}")

 


    # Set Phone number
    enter_number = adb.shell("input tap 550 970", device=serial)
    time.sleep(0.8)  # Wait for focus
    adb.shell("input keyevent 123", device=serial)  # move end
    for _ in range(16):
        adb.shell("input keyevent 67", device=serial)  # backspace
    time.sleep(0.2)
    number = num.phone_number
    if number:
        adb.shell(f"input text {number}", device=serial)

    time.sleep(0.6)  # let keyboard settle
    submit_number = adb.shell("input tap 950 1100", device=serial)  # blue arrow
    time.sleep(1.2)

    # If still on phone page, retry submit once
    if _still_on_phone_screen(adb, serial, logger):
        time.sleep(0.8)
        submit_number_retry = adb.shell("input tap 950 1100", device=serial)
        time.sleep(1.2)
        if logger:
            logger.info("Submit retry tap (950,1100) -> %s", (submit_number_retry or "").strip())
        if _still_on_phone_screen(adb, serial, logger):
            return False, "phone_submit_failed", None, None

    time.sleep(0.5)
    is_this_correct_number = adb.shell("input tap 900 859", device=serial)
    time.sleep(1.5)

    time.sleep(0.5)
    pls_allow_read_call_logs = adb.shell("input tap 850 1350", device=serial)
    time.sleep(1.5)

    # Tg step 7
    time.sleep(0.5)
    access_phone_logs = adb.shell("input tap 820 1142", device=serial)
    time.sleep(1.5)

    #Submitted waiting for response from Telegram now....

    if logger:
        logger.info("Entering phone number tap (550,970) -> %s", (number or "").strip())
        logger.info("Submitting phone number tap (950,1100) -> %s", (submit_number or "").strip())
        logger.info("Approving number tap (900,859) -> %s", (is_this_correct_number or "").strip())
        logger.info("Approving call logs tap (850,1350) -> %s", (pls_allow_read_call_logs or "").strip())
        logger.info("Approving phone logs tap (850,1350) -> %s", (access_phone_logs or "").strip())

    return True, None, phone_key, num.order_id


def _still_on_phone_screen(adb: ADBClient, serial: str | None, logger=None) -> bool:
    if not serial:
        return False
    phrases = ["Your phone number", "Enter your phone number", "Country", "Next"]
    try:
        adb.shell("uiautomator dump /sdcard/phone_screen.xml", device=serial)
        xml = adb.shell("cat /sdcard/phone_screen.xml", device=serial) or ""
        return any(p in xml for p in phrases)
    except Exception as exc:
        if logger:
            logger.debug("phone screen detect failed: %s", exc)
        return False


def _short_error(exc: Exception) -> str:
    text = str(exc)
    if "<" in text:
        text = text.split("<", 1)[0]
    if "\n" in text:
        text = text.splitlines()[0]
    return (text or "unknown error")[:200]
