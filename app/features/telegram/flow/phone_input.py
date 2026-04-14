from __future__ import annotations

import re
import time
from app.adb.client import ADBClient
from app.features.fivesim import (
    FiveSimPurchaseError,
    FiveSimService,
    load_fivesim_config,
    create_account_record,
    upsert_order,
    update_account_record,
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
    if logger:
        logger.info("5sim max price: %s", cfg.max_price_per_number)
    try:
        num = svc.buy_cheapest_number_within_limit(
            country=cfg.default_country,
            product=cfg.default_product,
            operator=cfg.default_operator,
            max_price=cfg.max_price_per_number,
            prefer_cheapest=cfg.prefer_cheapest,
            logger=logger,
        )
    except FiveSimPurchaseError as exc:
        if logger:
            logger.error("5sim buy failed reason=%s detail=%s", exc.reason, exc.detail or "none")
        return False, f"5sim error: {exc.reason}", None, None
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
    raw_number = (num.phone_number or "").strip()
    normalized_digits = _normalize_phone_digits(raw_number)
    phone_key = normalized_digits
    if not normalized_digits:
        if logger:
            logger.error("telegram_phone_input invalid number: raw=%s", raw_number)
        return False, "invalid_phone_number", None, None
    if logger:
        logger.info(
            "telegram_phone_input raw_bought_number=%s normalized_digits=%s",
            raw_number,
            normalized_digits,
        )
    upsert_order(
        num  # type: ignore[arg-type]
    )  # structural compat: FiveSimNumber shares needed fields
    print(f"5sim number: {num.phone_number}")
    print(f"Account record created: {record_path}")
    try:
        update_account_record(
            phone_key,
            {
                "status": "TG_APP_OPENED",
                "state": "TG_APP_OPENED",
                "telegram": {
                    "app_opened": True,
                    "phone_entered": False,
                    "code_requested": False,
                    "code_received": False,
                    "logged_in": False,
                },
            },
        )
    except Exception:
        pass

 


    # Set Phone number
    enter_number = adb.shell("input tap 550 970", device=serial)
    input_method = "direct_digits"
    verify_ok = _enter_phone_digits(
        adb=adb,
        serial=serial,
        digits=normalized_digits,
        logger=logger,
        slow=False,
    )
    if not verify_ok:
        input_method = "digit_by_digit_fallback"
        verify_ok = _enter_phone_digits(
            adb=adb,
            serial=serial,
            digits=normalized_digits,
            logger=logger,
            slow=True,
        )
    if logger:
        logger.info(
            "telegram_phone_input verification_before_submit method=%s verified=%s",
            input_method,
            verify_ok,
        )
    if not verify_ok:
        return False, "phone_input_not_verified", None, None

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
    try:
        update_account_record(
            phone_key,
            {
                "status": "TG_CODE_REQUESTED",
                "state": "TG_CODE_REQUESTED",
                "telegram": {
                    "app_opened": True,
                    "phone_entered": True,
                    "code_requested": True,
                    "code_received": False,
                    "logged_in": False,
                },
            },
        )
    except Exception:
        pass

    if logger:
        logger.info("Entering phone number tap (550,970) -> %s", (normalized_digits or "").strip())
        logger.info("Phone input method used -> %s", input_method)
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


def _normalize_phone_digits(raw: str | None) -> str:
    if not raw:
        return ""
    return "".join(ch for ch in raw if ch.isdigit())


def _focus_and_clear_phone_field(adb: ADBClient, serial: str) -> None:
    adb.shell("input tap 550 970", device=serial)
    time.sleep(0.8)
    adb.shell("input keyevent 123", device=serial)  # MOVE_END
    for _ in range(20):
        adb.shell("input keyevent 67", device=serial)  # DEL
    time.sleep(0.2)


def _enter_phone_digits(*, adb: ADBClient, serial: str, digits: str, logger=None, slow: bool = False) -> bool:
    _focus_and_clear_phone_field(adb, serial)
    if slow:
        for ch in digits:
            adb.shell(f"input text {ch}", device=serial)
            time.sleep(0.09)
    else:
        adb.shell(f"input text {digits}", device=serial)
    time.sleep(0.5)
    verified = _verify_phone_digits_visible(adb=adb, serial=serial, digits=digits, logger=logger)
    if logger:
        logger.info(
            "telegram_phone_input method=%s verify_result=%s",
            "digit_by_digit" if slow else "direct",
            verified,
        )
    return verified


def _verify_phone_digits_visible(*, adb: ADBClient, serial: str, digits: str, logger=None) -> bool:
    try:
        adb.shell("uiautomator dump /sdcard/tg_phone_verify.xml", device=serial)
        xml = adb.shell("cat /sdcard/tg_phone_verify.xml", device=serial) or ""
    except Exception as exc:
        if logger:
            logger.debug("telegram_phone_input verification dump failed: %s", exc)
        return False
    xml_digits = re.sub(r"\D", "", xml)
    tails = _build_digit_tails(digits)
    matched_tail = next((tail for tail in tails if tail and tail in xml_digits), None)
    if logger:
        logger.info(
            "telegram_phone_input verification tails=%s matched_tail=%s",
            tails,
            matched_tail or "none",
        )
    return matched_tail is not None


def _build_digit_tails(digits: str) -> list[str]:
    lengths = [8, 7, 6]
    out: list[str] = []
    for ln in lengths:
        if len(digits) >= ln:
            tail = digits[-ln:]
            if tail not in out:
                out.append(tail)
    return out


def _short_error(exc: Exception) -> str:
    text = str(exc)
    if "<" in text:
        text = text.split("<", 1)[0]
    if "\n" in text:
        text = text.splitlines()[0]
    return (text or "unknown error")[:200]
