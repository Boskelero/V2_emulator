from __future__ import annotations

import time
import re
import random
from app.adb.client import ADBClient
from app.features.fivesim import (
    update_account_record,
    update_order_status,
    FiveSimService,
    load_fivesim_config,
)
from app.features.fivesim.storage import (
    move_account_to_failed,
    load_current_account_record,
    ACCOUNTS_ACTIVE_DIR,
    ACCOUNTS_FAILED_DIR,
)
from app.features.sockstun.config import load_sockstun_config
from pathlib import Path


def wait_for_code_screen(adb: ADBClient, serial: str | None, phone_key: str, logger=None) -> tuple[bool, str | None]:
    """
    Poll Telegram UI after phone submission.
    Success only when the real SMS code screen is detected.
    Fail fast on email prompt.
    Handle intermediate "tap to get code via SMS" by tapping once, then continue polling.
    """
    if not serial:
        return False, "No ADB serial provided"

    timeout = 90  # allow more time for slow Telegram transitions
    interval = 2.0
    warmup = 3.0  # initial pause before polling
    email_keys = [
        "Add Email",
        "Your email",
        "Please enter your valid email address",
        "Sign in with Google",
    ]
    banned_keys = [
        "This phone number is banned",
        "phone number is banned",
        "number is banned",
        "Too many attempts,"
    ]
    sms_request_keys = [
        "Check your Telegram messages",
        "Tap to get a code via SMS",
        "We've sent the code to the Telegram app",
    ]
    didnt_get_code_keys = [
        "Didn't get the code?",
    ]
    sms_success_keys = [
        "Enter code",
        "We've sent an SMS with an activation code",
        "activation code to your phone",
        "Verification code",
        "Confirmation code",
        "Login code",
        "SMS code",
    ]

    sms_request_tapped = False
    time.sleep(warmup)
    end = time.time() + timeout

    while time.time() < end:
        try:
            adb.shell("uiautomator dump /sdcard/window_dump.xml", device=serial)
            xml = adb.shell("cat /sdcard/window_dump.xml", device=serial) or ""

            matched_email = _match_any(xml, email_keys)
            if matched_email:
                _fail_and_move(
                    phone_key,
                    "email_prompt",
                    adb=adb,
                    serial=serial,
                    logger=logger,
                    uninstall=True,
                )
                if logger:
                    logger.info("classified_next_page=email_prompt via %s", matched_email)
                return False, "email_prompt"

            matched_banned = _match_any(xml, banned_keys)
            if matched_banned:
                _fail_and_move(
                    phone_key,
                    "banned_number",
                    adb=adb,
                    serial=serial,
                    logger=logger,
                    uninstall=True,
                )
                if logger:
                    logger.info("classified_next_page=banned_number via %s", matched_banned)
                return False, "banned_number"

            matched_didnt_get = _match_any(xml, didnt_get_code_keys)
            if matched_didnt_get:
                _fail_and_move(
                    phone_key,
                    "didnt_get_code",
                    adb=adb,
                    serial=serial,
                    logger=logger,
                    uninstall=True,
                )
                if logger:
                    logger.info("classified_next_page=didnt_get_code via %s", matched_didnt_get)
                return False, "didnt_get_code"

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

    _fail_and_move(
        phone_key,
        "code_prompt_timeout",
        adb=adb,
        serial=serial,
        logger=logger,
        uninstall=True,
    )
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


def _maybe_uninstall_telegram(*, adb: ADBClient, serial: str | None, phone_key: str, logger=None) -> None:
    """
    Best-effort uninstall of Telegram when flow hits a hard failure (e.g., email prompt).
    Tries packages from config + account record, falling back to both known ids.
    """
    if not serial:
        return
    from app.features.fivesim.storage import load_current_account_record
    import json
    from app.features.telegram.config import load_telegram_config

    cfg_pkg = load_telegram_config().package or "org.telegram.messenger"
    candidates: list[str] = []
    if cfg_pkg:
        candidates.append(cfg_pkg)

    record = load_current_account_record() or {}
    if record.get("phone_key") == phone_key:
        pkg = (record.get("telegram") or {}).get("package")
        if pkg:
            candidates.append(pkg)
    else:
        # try active or failed file directly
        for base in (ACCOUNTS_ACTIVE_DIR, ACCOUNTS_FAILED_DIR):
            path = base / f"{phone_key}.json"
            if path.exists():
                try:
                    data = json.loads(path.read_text(encoding="utf-8") or "{}")
                    pkg = (data.get("telegram") or {}).get("package")
                    if pkg:
                        candidates.append(pkg)
                    break
                except Exception:
                    continue

    # Always try both known package ids as fallbacks.
    candidates.extend(["org.telegram.messenger", "org.telegram.messenger.web"])

    # Deduplicate while preserving order.
    seen = set()
    ordered_candidates = []
    for p in candidates:
        if p and p not in seen:
            seen.add(p)
            ordered_candidates.append(p)

    try:
        for pkg in ordered_candidates:
            adb.shell(f"pm uninstall {pkg}", device=serial)
            if logger:
                logger.info("Uninstalled Telegram package after failure: %s", pkg)
    except Exception as exc:
        if logger:
            logger.debug("Telegram uninstall skipped/failed: %s", exc)


def _maybe_uninstall_sockstun(*, adb: ADBClient, serial: str | None, logger=None) -> None:
    """
    Best-effort uninstall of Sockstun on hard failure.
    """
    if not serial:
        return
    cfg = load_sockstun_config()
    candidates = [cfg.package or "hev.sockstun", "hev.sockstun"]

    seen = set()
    ordered_candidates = []
    for p in candidates:
        if p and p not in seen:
            seen.add(p)
            ordered_candidates.append(p)

    try:
        for pkg in ordered_candidates:
            adb.shell(f"pm uninstall {pkg}", device=serial)
            if logger:
                logger.info("Uninstalled Sockstun package after failure: %s", pkg)
            else:
                print(f"Uninstalled Sockstun package after failure: {pkg}")
    except Exception as exc:
        if logger:
            logger.debug("Sockstun uninstall skipped/failed: %s", exc)


def _get_proxy_raw(phone_key: str | None) -> str | None:
    if not phone_key:
        return None
    import json

    for base in (ACCOUNTS_ACTIVE_DIR, ACCOUNTS_FAILED_DIR):
        path = base / f"{phone_key}.json"
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8") or "{}")
                raw = (data.get("proxy") or {}).get("raw")
                if raw:
                    return raw
            except Exception:
                continue

    record = load_current_account_record() or {}
    if record.get("phone_key") == phone_key:
        return (record.get("proxy") or {}).get("raw")
    return None


def _remove_used_proxy(phone_key: str | None, logger=None) -> None:
    cfg = load_sockstun_config()
    path = cfg.proxy_list_path
    if not path.exists():
        if logger:
            logger.info("Proxy list not found; skip removal (%s)", path)
        return

    target = _get_proxy_raw(phone_key)
    lines = path.read_text(encoding="utf-8").splitlines()

    removed = False
    new_lines: list[str] = []

    if target:
        target_strip = target.strip()
        for line in lines:
            if not removed and line.strip() == target_strip:
                removed = True
                continue
            new_lines.append(line)
    else:
        # Fallback: remove first non-empty line
        for line in lines:
            if not removed and line.strip():
                removed = True
                continue
            new_lines.append(line)

    if removed:
        path.write_text("\n".join(new_lines) + ("\n" if new_lines else ""), encoding="utf-8")
        msg = f"proxy removed from list: {target}" if target else "proxy removed from list (fallback first line)"
        if logger:
            logger.info(msg)
        else:
            print(msg)
    else:
        if logger:
            logger.info("proxy not found in list; no removal performed (target=%s)", target)
        else:
            print(f"proxy not found in list; no removal performed (target={target})")


def enter_sms_code_from_fivesim(
    *,
    adb: ADBClient,
    serial: str | None,
    phone_key: str,
    order_id: str | None,
    logger=None,
    timeout: int = 100,
    interval: float = 5.0,
) -> tuple[bool, str | None]:
    """
    Poll 5sim for SMS, paste code into Telegram code field, and finish the order.
    """
    if not serial:
        return False, "No ADB serial provided"
    if not order_id:
        return False, "Missing order id"

    svc = FiveSimService(load_fivesim_config())
    # If JSON already has sms_code, try it immediately.
    existing_code = _load_sms_code(phone_key)
    if existing_code:
        ok = _enter_and_verify_code(adb, serial, existing_code, phone_key=phone_key, logger=logger)
        if ok:
            update_account_record(
                phone_key,
                {"status": "CODE_RECEIVED", "telegram": {"code_received": True}, "sms_code": existing_code},
            )
            return True, None
        _fail_and_move(
            phone_key,
            "sms_code_input_failed",
            adb=adb,
            serial=serial,
            logger=logger,
            uninstall=True,
        )
        return False, "sms_code_input_failed"

    end = time.time() + timeout
    last_status = None

    while time.time() < end:
        try:
            order = svc.check_order(order_id)
        except Exception as exc:
            last_status = str(exc)
            if logger:
                logger.debug("check_order failed: %s", exc)
            time.sleep(interval)
            continue

        update_order_status(order_id, status=order.status, sms=order.sms)
        code = _extract_code(order.sms)
        if code:
            if _enter_and_verify_code(adb, serial, code, phone_key=phone_key, logger=logger):
                update_account_record(
                    phone_key,
                    {"status": "CODE_RECEIVED", "telegram": {"code_received": True}, "sms_code": code},
                )
                update_order_status(order_id, status="CODE_RECEIVED", code=code, sms=order.sms)
                try:
                    svc.finish_order(order_id)
                except Exception:
                    pass
                return True, None
            _fail_and_move(
                phone_key,
                "sms_code_input_failed",
                adb=adb,
                serial=serial,
                logger=logger,
                uninstall=True,
            )
            return False, "sms_code_input_failed"

        status_upper = (order.status or "").upper()
        if status_upper in {"CANCELED", "CANCELLED", "BANNED"}:
            return False, f"Order {status_upper.lower()}"

        last_status = order.status
        time.sleep(interval)

    reason = "sms_timeout_received" if (last_status or "").strip().upper() == "RECEIVED" else "sms_timeout"
    _fail_and_move(phone_key, reason, adb=adb, serial=serial, logger=logger, uninstall=True)
    return False, f"SMS timeout ({last_status or 'no sms'})"


def _focus_code_field(adb: ADBClient, serial: str, logger=None) -> None:
    # Best-effort tap to ensure focus on code input.
    try:
        adb.shell("input tap 540 900", device=serial)
        time.sleep(0.4)
    except Exception as exc:
        if logger:
            logger.debug("focus tap failed: %s", exc)


def _type_code(adb: ADBClient, serial: str, code: str, logger=None) -> bool:
    code = str(code)
    if not code:
        return False
    try:
        # ensure focus and clear existing digits
        adb.shell("input keyevent 122", device=serial)  # MOVE_HOME
        for _ in range(12):
            adb.shell("input keyevent 67", device=serial)  # DEL/BACKSPACE
        time.sleep(0.2)

        # type digit-by-digit to reduce drop risk
        for ch in code:
            adb.shell(f"input text {ch}", device=serial)
            time.sleep(0.15)

        adb.shell("input keyevent 66", device=serial)  # ENTER
        time.sleep(0.8)
        if logger:
            logger.info("Entered SMS code into Telegram.")
        return True
    except Exception as exc:
        if logger:
            logger.warning("failed to enter code: %s", exc)
        return False


def _extract_code(messages) -> str | None:
    for msg in messages:
        if getattr(msg, "code", None):
            return str(msg.code)
        text = getattr(msg, "text", "") or ""
        code = _find_digits(text)
        if code:
            return code
    return None


def _find_digits(text: str) -> str | None:
    m = re.search(r"\b(\d{4,8})\b", text)
    return m.group(1) if m else None


def _load_sms_code(phone_key: str) -> str | None:
    # try current account first
    record = load_current_account_record() or {}
    if record.get("phone_key") == phone_key:
        return record.get("sms_code")
    path = Path(ACCOUNTS_ACTIVE_DIR) / f"{phone_key}.json"
    if path.exists():
        import json
        try:
            data = json.loads(path.read_text(encoding="utf-8") or "{}")
            return data.get("sms_code")
        except Exception:
            return None
    return None


def _verify_code_present(adb: ADBClient, serial: str, expected: str, logger=None) -> bool:
    try:
        adb.shell("uiautomator dump /sdcard/code_check.xml", device=serial)
        xml = adb.shell("cat /sdcard/code_check.xml", device=serial) or ""
        ok = expected in xml
        if logger:
            logger.info("code_field_check: expected_present=%s", ok)
        return ok
    except Exception as exc:
        if logger:
            logger.debug("code field verify failed: %s", exc)
        return False


def _detect_profile_info(adb: ADBClient, serial: str, logger=None) -> bool:
    phrases = ["Profile info", "First name", "Last name"]
    try:
        adb.shell("uiautomator dump /sdcard/profile_info.xml", device=serial)
        xml = adb.shell("cat /sdcard/profile_info.xml", device=serial) or ""
        found = _match_any(xml, phrases) is not None
        if found and logger:
            logger.info("Detected profile info screen.")
        return found
    except Exception as exc:
        if logger:
            logger.debug("profile info detect failed: %s", exc)
        return False


def _handle_profile_info(adb: ADBClient, serial: str, phone_key: str | None, logger=None) -> bool:
    name = _random_first_name()
    try:
        adb.shell("input tap 540 950", device=serial)  # focus first name field (best-effort)
        time.sleep(0.3)
        adb.shell("input keyevent 123", device=serial)
        for _ in range(20):
            adb.shell("input keyevent 67", device=serial)
        adb.shell(f"input text {name}", device=serial)
        time.sleep(0.5)
        adb.shell("input tap 945 1800", device=serial)  # continue button
        time.sleep(1.5)
        # follow-up popup/button
        adb.shell("input tap 879 1806", device=serial)
        time.sleep(1.0)
    except Exception as exc:
        if logger:
            logger.debug("profile submit failed: %s", exc)
        _fail(phone_key or "", "profile_submit_failed")
        return False

    if phone_key:
        update_account_record(
            phone_key,
            {"telegram": {"logged_in": True, "profile_first_name": name}, "status": "LOGIN_OK"},
        )
    return True


def _random_first_name() -> str:
    names = ["Alex", "Sam", "Max", "Leo", "Mia", "Ava", "Noah", "Liam", "Eli", "Zoe"]
    return random.choice(names)


def _detect_2fa_password(adb: ADBClient, serial: str, logger=None) -> bool:
    phrases = [
        "Your password",
        "Two-Step Verification enabled",
        "additional password",
    ]
    try:
        adb.shell("uiautomator dump /sdcard/after_code.xml", device=serial)
        xml = adb.shell("cat /sdcard/after_code.xml", device=serial) or ""
        found = _match_any(xml, phrases) is not None
        if found and logger:
            logger.info("Detected 2FA password screen.")
        return found
    except Exception as exc:
        if logger:
            logger.debug("2FA detect failed: %s", exc)
        return False


def _enter_and_verify_code(adb: ADBClient, serial: str, code: str, phone_key: str | None = None, logger=None) -> bool:
    _focus_code_field(adb, serial, logger)
    if not _type_code(adb, serial, code, logger):
        return False
    if _detect_profile_info(adb, serial, logger):
        return _handle_profile_info(adb, serial, phone_key=phone_key, logger=logger)
    if not _verify_code_present(adb, serial, code, logger):
        return False
    if _detect_2fa_password(adb, serial, logger):
        _fail_and_move(
            phone_key,
            "ACCOUNT_REQUIRES_2FA_PASSWORD",
            adb=adb,
            serial=serial,
            logger=logger,
            uninstall=True,
        )
        return False
    return True


def _fail_and_move(phone_key: str | None, reason: str, *, adb: ADBClient | None, serial: str | None, logger=None, uninstall: bool = False) -> None:
    if phone_key:
        update_account_record(
            phone_key,
            {"status": "FAILED", "failure": {"has_failed": True, "step": reason, "reason": reason}},
        )
        try:
            move_account_to_failed(phone_key)
        except Exception:
            pass
    if uninstall:
        _maybe_uninstall_telegram(adb=adb, serial=serial, phone_key=phone_key or "", logger=logger)
        _maybe_uninstall_sockstun(adb=adb, serial=serial, logger=logger)
        _remove_used_proxy(phone_key, logger=logger)
        if logger:
            logger.info("Hard-failure cleanup completed")
        else:
            print("Hard-failure cleanup completed")
