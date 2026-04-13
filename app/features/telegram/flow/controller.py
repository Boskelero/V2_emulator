from __future__ import annotations

from app.adb.client import ADBClient
from app.features.fivesim import load_current_account_record, update_account_record
from .start import enter_telegram
from .phone_input import enter_phone_number
from .code_verification import (
    wait_for_code_screen,
    enter_sms_code_from_fivesim,
    detect_email_prompt_snapshot,
    hard_fail_email_prompt,
)


def start_controller(adb: ADBClient, serial: str | None, logger=None) -> tuple[bool, str | None]:
    """Telegram flow: open app, submit phone, verify next page (SMS code)."""
    if not serial:
        return False, "No ADB serial provided"

    ok, err = enter_telegram(adb=adb, serial=serial, logger=logger)
    if not ok:
        return False, err

    ok, err, phone_key, order_id = enter_phone_number(adb=adb, serial=serial, logger=logger)
    if not ok:
        return False, err

    _mark_tg_progress(
        phone_key=phone_key,
        status="TG_PHONE_ENTERED",
        telegram_patch={"phone_entered": True},
    )

    wait_ok, wait_reason = wait_for_code_screen(adb=adb, serial=serial, phone_key=phone_key, logger=logger)
    if logger:
        logger.info(
            "wait_for_code_screen_result phone_key=%s ok=%s reason=%s",
            phone_key,
            wait_ok,
            wait_reason or "none",
        )

    if not wait_ok and wait_reason == "code_prompt_timeout":
        email_detected, email_marker = detect_email_prompt_snapshot(
            adb=adb,
            serial=serial,
            logger=logger,
            attempts=2,
            interval=0.8,
        )
        if email_detected:
            if logger:
                logger.info("telegram_email_prompt_detected_after_timeout_recheck marker=%s", email_marker)
                logger.info("classified_next_page=email_prompt via %s", email_marker)
            hard_fail_email_prompt(
                phone_key=phone_key,
                adb=adb,
                serial=serial,
                logger=logger,
            )
            return False, "email_prompt"

    hard_stop_reasons = {"email_prompt", "banned_number", "didnt_get_code"}
    if not wait_ok and wait_reason in hard_stop_reasons:
        return False, wait_reason

    snapshot = _sms_phase_snapshot(phone_key=phone_key, provided_order_id=order_id)
    if snapshot["sms_code"]:
        sms_phase_reason = "existing_sms_code_present"
    elif wait_ok and wait_reason in {"sms_request", "code_waiting"}:
        sms_phase_reason = wait_reason
    elif wait_ok:
        sms_phase_reason = "code_screen_ready"
    else:
        sms_phase_reason = f"fallback_after_{wait_reason or 'unknown'}"

    if logger:
        logger.info(
            "entered_telegram_sms_code_phase phone_key=%s order_id=%s account_status=%s sms_code_present=%s enter_reason=%s wait_ok=%s wait_reason=%s",
            snapshot["phone_key"],
            snapshot["order_id"],
            snapshot["status"],
            bool(snapshot["sms_code"]),
            sms_phase_reason,
            wait_ok,
            wait_reason or "none",
        )

    _mark_tg_progress(
        phone_key=phone_key,
        status="TG_CODE_REQUESTED",
        telegram_patch={"phone_entered": True, "code_requested": True},
    )

    ok, err = enter_sms_code_from_fivesim(
        adb=adb,
        serial=serial,
        phone_key=phone_key,
        order_id=snapshot["order_id"] or order_id,
        logger=logger,
    )
    if not ok:
        return False, err

    _mark_tg_progress(
        phone_key=phone_key,
        status="TG_LOGGED_IN",
        telegram_patch={"phone_entered": True, "code_requested": True, "code_received": True, "logged_in": True},
    )
    return True, None


def _sms_phase_snapshot(*, phone_key: str | None, provided_order_id: str | None) -> dict:
    current = load_current_account_record() or {}
    current_phone = current.get("phone_key")
    current_order = current.get("order_id")
    current_status = current.get("status") or current.get("state")
    sms_code = current.get("sms_code")

    resolved_phone = phone_key or current_phone
    resolved_order = current_order if (resolved_phone and current_phone == resolved_phone and current_order) else (provided_order_id or current_order)

    return {
        "phone_key": resolved_phone,
        "order_id": resolved_order,
        "status": current_status,
        "sms_code": sms_code,
    }


def _mark_tg_progress(*, phone_key: str | None, status: str, telegram_patch: dict | None = None) -> None:
    if not phone_key:
        return
    updates = {
        "status": status,
        "state": status,
    }
    if telegram_patch:
        updates["telegram"] = telegram_patch
    try:
        update_account_record(phone_key, updates)
    except Exception:
        pass
