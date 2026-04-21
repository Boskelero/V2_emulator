from __future__ import annotations

import time
import re
import random
import subprocess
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
from app.features.telegram.config import load_telegram_config
from pathlib import Path


EMAIL_PROMPT_MARKERS = [
    "Your email",
    "Please enter your valid email address",
    "Check Your Email",
    "Please enter the code we have sent to your email",
    "code we have sent to your email",
    "Reset now via SMS",
    "Email will be reset in",
    "sent to your email",
]

STRICT_EMAIL_PROMPT_MARKERS = [
    "Check Your Email",
    "Please enter the code we have sent to your email",
    "code we have sent to your email",
    "Reset now via SMS",
    "Email will be reset in",
    "sent to your email",
]


def _safe_ui_dump(
    adb: ADBClient,
    serial: str | None,
    *,
    remote_path: str = "/sdcard/window_dump.xml",
    logger=None,
    shell_timeout: int = 8,
) -> tuple[bool, str, str | None]:
    """
    Safe bounded UI dump that cannot block indefinitely.
    Returns: (ok, xml_text, reason)
    """
    if not serial:
        return False, "", "no_serial"

    try:
        adb.shell(f"uiautomator dump {remote_path}", device=serial, timeout=shell_timeout)
    except subprocess.TimeoutExpired:
        return False, "", "dump_timeout"
    except Exception as exc:
        reason = "dump_timeout" if "timed out" in str(exc).lower() else "dump_failed"
        if logger:
            logger.debug("safe ui dump failed at dump step: %s", exc)
        return False, "", reason

    try:
        xml = adb.shell(f"cat {remote_path}", device=serial, timeout=shell_timeout) or ""
    except subprocess.TimeoutExpired:
        return False, "", "cat_timeout"
    except Exception as exc:
        reason = "cat_timeout" if "timed out" in str(exc).lower() else "cat_failed"
        if logger:
            logger.debug("safe ui dump failed at cat step: %s", exc)
        return False, "", reason

    if not xml.strip():
        return False, "", "no_xml"
    return True, xml, None


def wait_for_code_screen(adb: ADBClient, serial: str | None, phone_key: str, logger=None) -> tuple[bool, str | None]:
    """
    Poll Telegram UI after phone submission.
    Success only when the real SMS code screen is detected.
    Fail fast on email prompt.
    Handle intermediate "tap to get code via SMS" by tapping once, then
    immediately switching to dedicated SMS polling phase.
    """
    if not serial:
        return False, "No ADB serial provided"

    timeout = 90  # allow more time for slow Telegram transitions
    warmup = 1.5  # faster first check for obvious email/reset screens
    fast_interval = 1.0
    slow_interval = 2.0
    fast_poll_window = 15.0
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
    phone_invalid_keys = [
        "phone number is invalid",
        "invalid phone number",
        "enter a valid phone number",
    ]

    sms_request_tapped = False
    dump_failures = 0
    dump_timeout_failures = 0
    saw_blocking_marker = False
    didnt_get_first_seen_at: float | None = None
    didnt_get_hits = 0
    didnt_get_confirm_hits = 3
    didnt_get_grace_seconds = 8.0
    time.sleep(warmup)
    started_at = time.time()
    end = time.time() + timeout

    while time.time() < end:
        elapsed = time.time() - started_at
        current_interval = fast_interval if elapsed <= fast_poll_window else slow_interval

        try:
            ok_dump, xml, dump_reason = _safe_ui_dump(
                adb=adb,
                serial=serial,
                logger=logger,
                remote_path="/sdcard/window_dump.xml",
                shell_timeout=8,
            )
            if not ok_dump:
                dump_failures += 1
                if dump_reason in {"dump_timeout", "cat_timeout"}:
                    dump_timeout_failures += 1
                if logger:
                    logger.info("telegram_ui_dump_safe_failed reason=%s", dump_reason)

                if dump_timeout_failures >= 3 and elapsed >= 18.0 and not saw_blocking_marker:
                    if _is_telegram_foreground_fallback(adb=adb, serial=serial, logger=logger):
                        if logger:
                            logger.info(
                                "telegram_code_screen_fallback_engaged reason=repeated_ui_dump_timeouts elapsed=%.1fs dump_failures=%s",
                                elapsed,
                                dump_failures,
                            )
                            logger.info("telegram_code_screen_soft_assume_code_waiting")
                        update_account_record(
                            phone_key,
                            {
                                "status": "TG_CODE_REQUESTED",
                                "state": "TG_CODE_REQUESTED",
                                "telegram": {"phone_entered": True, "code_requested": True},
                            },
                        )
                        return True, "code_waiting_possible"
                time.sleep(current_interval)
                continue

            dump_failures = 0
            xml_low = xml.lower()
            matched_email = _match_email_prompt_strict(xml)
            if matched_email:
                saw_blocking_marker = True
                _fail_and_move(
                    phone_key,
                    "email_prompt",
                    adb=adb,
                    serial=serial,
                    logger=logger,
                    uninstall=True,
                )
                if logger:
                    logger.info("telegram_email_prompt_strict_match markers=%s", matched_email)
                    logger.info("classified_next_page=email_prompt via %s", matched_email)
                return False, "email_prompt"

            matched_banned = _match_any(xml, banned_keys)
            if matched_banned:
                saw_blocking_marker = True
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

            if _match_any(xml, phone_invalid_keys):
                saw_blocking_marker = True

            matched_req = _match_any(xml, sms_request_keys)
            matched_code = _match_any(xml, sms_success_keys)
            matched_didnt_get = _match_any(xml, didnt_get_code_keys)

            if matched_didnt_get and (matched_req or matched_code):
                if logger:
                    logger.info(
                        "didnt_get_code_suppressed_due_to_positive_marker positive=%s",
                        matched_code or matched_req,
                    )
                didnt_get_first_seen_at = None
                didnt_get_hits = 0

            if matched_req and not sms_request_tapped:
                if logger:
                    logger.info("classified_next_page=sms_request via %s", matched_req)
                print("Telegram: requesting SMS code...")
                try:
                    adb.shell("input tap 500 1215", device=serial)
                    sms_request_tapped = True
                    update_account_record(
                        phone_key,
                        {
                            "status": "TG_CODE_REQUESTED",
                            "state": "TG_CODE_REQUESTED",
                            "telegram": {"phone_entered": True, "code_requested": True, "sms_code_phase": True},
                        },
                    )
                    if logger:
                        logger.info("action=tap_sms_request")
                except Exception as exc:
                    if logger:
                        logger.warning("action=tap_sms_request_failed: %s", exc)
                time.sleep(1.5)
                if logger:
                    logger.info("entered_sms_code_phase phone_key=%s", phone_key)
                # Move immediately to dedicated 5sim polling + code insertion phase.
                return True, "sms_request"

            if matched_code:
                update_account_record(
                    phone_key,
                    {
                        "status": "TG_CODE_REQUESTED",
                        "state": "TG_CODE_REQUESTED",
                        "telegram": {"phone_entered": True, "code_requested": True},
                    },
                )
                if logger:
                    logger.info("classified_next_page=code_waiting via %s", matched_code)
                return True, "code_waiting"

            if matched_didnt_get:
                now = time.time()
                if didnt_get_first_seen_at is None:
                    didnt_get_first_seen_at = now
                    didnt_get_hits = 1
                    if logger:
                        logger.info("didnt_get_code_seen_once_waiting_recheck marker=%s", matched_didnt_get)
                    time.sleep(min(current_interval, 1.0))
                    continue

                didnt_get_hits += 1
                didnt_get_elapsed = now - didnt_get_first_seen_at
                if logger:
                    logger.info(
                        "didnt_get_code_recheck_attempt=%s elapsed=%.1fs marker=%s",
                        didnt_get_hits,
                        didnt_get_elapsed,
                        matched_didnt_get,
                    )

                if didnt_get_hits < didnt_get_confirm_hits or didnt_get_elapsed < didnt_get_grace_seconds:
                    time.sleep(min(current_interval, 1.0))
                    continue

                saw_blocking_marker = True
                _fail_and_move(
                    phone_key,
                    "didnt_get_code",
                    adb=adb,
                    serial=serial,
                    logger=logger,
                    uninstall=True,
                )
                if logger:
                    logger.info(
                        "didnt_get_code_confirmed_after_grace_window attempts=%s elapsed=%.1fs marker=%s",
                        didnt_get_hits,
                        didnt_get_elapsed,
                        matched_didnt_get,
                    )
                    logger.info("classified_next_page=didnt_get_code via %s", matched_didnt_get)
                return False, "didnt_get_code"
            else:
                didnt_get_first_seen_at = None
                didnt_get_hits = 0

        except Exception as exc:
            if logger:
                logger.debug("code prompt check failed: %s", exc)
        time.sleep(current_interval)

    matched_email, matched_marker = detect_email_prompt_snapshot(
        adb=adb,
        serial=serial,
        logger=logger,
        attempts=1,
        interval=0.5,
    )
    if matched_email:
        if logger:
            logger.info("telegram_email_prompt_strict_match markers=%s", matched_marker or "marker_unknown")
            logger.info("classified_next_page=email_prompt via timeout_snapshot %s", matched_marker or "marker_unknown")
        hard_fail_email_prompt(
            phone_key=phone_key,
            adb=adb,
            serial=serial,
            logger=logger,
        )
        return False, "email_prompt"

    final_elapsed = time.time() - started_at
    if not saw_blocking_marker and dump_timeout_failures >= 2 and _is_telegram_foreground_fallback(adb=adb, serial=serial, logger=logger):
        if logger:
            logger.info(
                "telegram_code_screen_fallback_engaged reason=timeout_with_dump_failures elapsed=%.1fs dump_timeouts=%s",
                final_elapsed,
                dump_timeout_failures,
            )
            logger.info("telegram_code_screen_soft_assume_code_waiting")
        update_account_record(
            phone_key,
            {
                "status": "TG_CODE_REQUESTED",
                "state": "TG_CODE_REQUESTED",
                "telegram": {"phone_entered": True, "code_requested": True},
            },
        )
        return True, "code_waiting_possible"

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
    text_low = (text or "").lower()
    for p in phrases:
        if (p or "").lower() in text_low:
            return p
    return None


def detect_email_prompt_snapshot(
    *,
    adb: ADBClient,
    serial: str | None,
    logger=None,
    attempts: int = 2,
    interval: float = 0.8,
) -> tuple[bool, str | None]:
    """
    Quick re-check helper for timeout edges:
    detect email/reset screens that should be hard-failed as email_prompt.
    """
    if not serial:
        return False, None
    for _ in range(max(1, attempts)):
        ok_dump, xml, dump_reason = _safe_ui_dump(
            adb=adb,
            serial=serial,
            logger=logger,
            remote_path="/sdcard/window_dump.xml",
            shell_timeout=8,
        )
        if not ok_dump:
            if logger:
                logger.info("telegram_ui_dump_safe_failed reason=%s", dump_reason)
            time.sleep(interval)
            continue
        matched = _match_email_prompt_strict(xml)
        if matched:
            return True, matched
        time.sleep(interval)
    return False, None


def hard_fail_email_prompt(
    *,
    phone_key: str | None,
    adb: ADBClient | None,
    serial: str | None,
    logger=None,
) -> None:
    if logger:
        logger.info("telegram_email_prompt_hard_failed phone_key=%s", phone_key)
    _fail_and_move(
        phone_key,
        "email_prompt",
        adb=adb,
        serial=serial,
        logger=logger,
        uninstall=True,
    )


def _match_email_prompt_strict(text: str) -> str | None:
    text_low = (text or "").lower()
    for marker in STRICT_EMAIL_PROMPT_MARKERS:
        marker_low = marker.lower()
        if marker_low and marker_low in text_low:
            return marker
    return None


def _is_telegram_foreground_fallback(*, adb: ADBClient, serial: str | None, logger=None) -> bool:
    if not serial:
        return False
    try:
        focus = adb.shell("dumpsys window windows", device=serial, timeout=6) or ""
    except Exception as exc:
        if logger:
            logger.debug("telegram foreground fallback check failed: %s", exc)
        return False
    focus_low = focus.lower()
    return ("org.telegram.messenger" in focus_low) or ("org.telegram.messenger.web" in focus_low)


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
    timeout: int = 110,
    interval: float = 4.0,
) -> tuple[bool, str | None]:
    """
    Dedicated SMS code phase:
      1) Resolve active account/order context
      2) Poll 5sim until code arrives or timeout
      3) Bring Telegram foreground and insert code
    """
    if not serial:
        return False, "No ADB serial provided"

    resolved_phone_key, resolved_order_id = _resolve_sms_phase_context(
        phone_key=phone_key,
        order_id=order_id,
        logger=logger,
    )
    if logger:
        logger.info(
            "entered_sms_code_phase phone_key=%s order_id=%s timeout=%ss interval=%.1fs",
            resolved_phone_key,
            resolved_order_id,
            timeout,
            interval,
        )

    if not resolved_phone_key:
        return False, "sms_code_phase_missing_phone"
    if not resolved_order_id:
        _fail_and_move(
            resolved_phone_key,
            "sms_code_phase_missing_order",
            adb=adb,
            serial=serial,
            logger=logger,
            uninstall=True,
        )
        return False, "sms_code_phase_missing_order"

    phone_key = resolved_phone_key
    order_id = resolved_order_id

    svc = FiveSimService(load_fivesim_config())
    update_account_record(
        phone_key,
        {
            "status": "TG_CODE_REQUESTED",
            "state": "TG_CODE_REQUESTED",
            "telegram": {"phone_entered": True, "code_requested": True, "sms_code_phase": True},
        },
    )

    # If JSON already has sms_code, try it immediately.
    existing_code = _load_sms_code(phone_key)
    if existing_code:
        if logger:
            logger.info("sms_code_phase_existing_code_found code=%s", existing_code)
        update_account_record(
            phone_key,
            {
                "status": "TG_CODE_RECEIVED",
                "state": "TG_CODE_RECEIVED",
                "sms_code": existing_code,
                "telegram": {"phone_entered": True, "code_requested": True, "code_received": True},
            },
        )
        ok, submit_reason = _submit_sms_code_best_effort(
            adb=adb,
            serial=serial,
            code=existing_code,
            phone_key=phone_key,
            logger=logger,
        )
        if ok:
            update_account_record(
                phone_key,
                {
                    "status": "TG_LOGGED_IN",
                    "state": "TG_LOGGED_IN",
                    "telegram": {
                        "phone_entered": True,
                        "code_requested": True,
                        "code_received": True,
                        "code_submitted": True,
                        "logged_in": True,
                    },
                    "sms_code": existing_code,
                },
            )
            if logger:
                logger.info("sms_code_phase_code_inserted source=existing_json code=%s", existing_code)
            return True, None
        _fail_and_move(
            phone_key,
            submit_reason or "sms_code_input_failed",
            adb=adb,
            serial=serial,
            logger=logger,
            uninstall=True,
        )
        return False, submit_reason or "sms_code_input_failed"

    end = time.time() + timeout
    last_status = None
    poll_attempt = 0
    received_without_code_started_at: float | None = None
    received_without_code_timeout = 25.0

    while time.time() < end:
        poll_attempt += 1
        elapsed = int(timeout - max(0.0, end - time.time()))
        if logger:
            logger.info(
                "sms_code_phase_poll attempt=%s elapsed=%ss phone_key=%s order_id=%s",
                poll_attempt,
                elapsed,
                phone_key,
                order_id,
            )
        try:
            order = svc.check_order(order_id)
        except Exception as exc:
            last_status = str(exc)
            if logger:
                logger.warning(
                    "sms_code_phase_5sim_poll_error attempt=%s order_id=%s error=%s",
                    poll_attempt,
                    order_id,
                    exc,
                )
            time.sleep(interval)
            continue

        update_order_status(order_id, status=order.status, sms=order.sms)
        sms_count = len(order.sms or [])
        if logger:
            logger.info(
                "sms_code_phase_5sim_status attempt=%s order_id=%s status=%s sms_count=%s",
                poll_attempt,
                order_id,
                order.status,
                sms_count,
            )

        code = _extract_code(order.sms)
        if code:
            if logger:
                logger.info(
                    "sms_code_phase_sms_found attempt=%s order_id=%s parsed_code=%s",
                    poll_attempt,
                    order_id,
                    code,
                )
            update_account_record(
                phone_key,
                {
                    "status": "TG_CODE_RECEIVED",
                    "state": "TG_CODE_RECEIVED",
                    "sms_code": code,
                    "telegram": {"phone_entered": True, "code_requested": True, "code_received": True},
                },
            )
            submit_ok, submit_reason = _submit_sms_code_best_effort(
                adb=adb,
                serial=serial,
                code=code,
                phone_key=phone_key,
                logger=logger,
            )
            if submit_ok:
                update_account_record(
                    phone_key,
                    {
                        "status": "TG_LOGGED_IN",
                        "state": "TG_LOGGED_IN",
                        "telegram": {
                            "phone_entered": True,
                            "code_requested": True,
                            "code_received": True,
                            "code_submitted": True,
                            "logged_in": True,
                        },
                        "sms_code": code,
                    },
                )
                update_order_status(order_id, status="CODE_RECEIVED", code=code, sms=order.sms)
                if logger:
                    logger.info(
                        "sms_code_phase_code_inserted attempt=%s order_id=%s code=%s",
                        poll_attempt,
                        order_id,
                        code,
                    )
                try:
                    svc.finish_order(order_id)
                except Exception:
                    pass
                return True, None
            _fail_and_move(
                phone_key,
                submit_reason or "sms_code_input_failed",
                adb=adb,
                serial=serial,
                logger=logger,
                uninstall=True,
            )
            return False, submit_reason or "sms_code_input_failed"

        status_upper = (order.status or "").upper()
        if status_upper == "RECEIVED" and sms_count == 0:
            if received_without_code_started_at is None:
                received_without_code_started_at = time.time()
                if logger:
                    logger.info(
                        "sms_received_without_code_wait_started order_id=%s timeout=%.0fs",
                        order_id,
                        received_without_code_timeout,
                    )
            elapsed_received = time.time() - received_without_code_started_at
            if logger:
                logger.info(
                    "sms_received_without_code_elapsed order_id=%s elapsed=%.1fs",
                    order_id,
                    elapsed_received,
                )
            if elapsed_received >= received_without_code_timeout:
                if logger:
                    logger.warning(
                        "sms_received_without_code_timeout order_id=%s elapsed=%.1fs timeout=%.0fs",
                        order_id,
                        elapsed_received,
                        received_without_code_timeout,
                    )
                _fail_and_move(
                    phone_key,
                    "sms_received_without_code_timeout",
                    adb=adb,
                    serial=serial,
                    logger=logger,
                    uninstall=True,
                )
                return False, "sms_received_without_code_timeout"
        else:
            received_without_code_started_at = None

        if status_upper in {"CANCELED", "CANCELLED", "BANNED"}:
            reason = f"sms_order_{status_upper.lower()}"
            _fail_and_move(phone_key, reason, adb=adb, serial=serial, logger=logger, uninstall=True)
            return False, reason

        last_status = order.status
        if logger:
            logger.info(
                "sms_code_phase_no_sms_yet attempt=%s order_id=%s status=%s",
                poll_attempt,
                order_id,
                order.status,
            )
        time.sleep(interval)

    reason = "sms_code_not_received" if (last_status or "").strip().upper() == "RECEIVED" else "sms_code_phase_timeout"
    _fail_and_move(phone_key, reason, adb=adb, serial=serial, logger=logger, uninstall=True)
    return False, reason


def _resolve_sms_phase_context(*, phone_key: str | None, order_id: str | None, logger=None) -> tuple[str | None, str | None]:
    resolved_phone = (phone_key or "").strip() or None
    provided_order = _normalize_order_id(order_id)

    order_from_phone = _load_order_id_from_phone_record(resolved_phone)

    current = load_current_account_record() or {}
    current_phone = (current.get("phone_key") or "").strip() or None
    current_order = _normalize_order_id(current.get("order_id"))

    if not resolved_phone and current_phone:
        resolved_phone = current_phone

    resolved_order = order_from_phone or provided_order or current_order

    if (
        resolved_phone
        and current_phone
        and current_phone == resolved_phone
        and current_order
        and resolved_order != current_order
    ):
        if logger:
            logger.warning(
                "sms_code_phase_order_mismatch phone_key=%s using_current_order_id=%s instead_of=%s",
                resolved_phone,
                current_order,
                resolved_order,
            )
        resolved_order = current_order

    if logger:
        logger.info(
            "sms_code_phase_context phone_key=%s provided_order_id=%s account_order_id=%s current_order_id=%s resolved_order_id=%s",
            resolved_phone,
            order_id,
            order_from_phone,
            current_order,
            resolved_order,
        )

    return resolved_phone, resolved_order


def _normalize_order_id(order_id: str | None) -> str | None:
    if order_id is None:
        return None
    raw = str(order_id).strip()
    if not raw or raw.lower() in {"unknown-order", "none", "null"}:
        return None
    return raw


def _load_order_id_from_phone_record(phone_key: str | None) -> str | None:
    if not phone_key:
        return None
    import json

    for base in (ACCOUNTS_ACTIVE_DIR, ACCOUNTS_FAILED_DIR):
        path = Path(base) / f"{phone_key}.json"
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8") or "{}")
            order_id = _normalize_order_id(data.get("order_id"))
            if order_id:
                return order_id
        except Exception:
            continue
    return None


def _submit_sms_code_best_effort(
    *,
    adb: ADBClient,
    serial: str,
    code: str,
    phone_key: str,
    logger=None,
) -> tuple[bool, str | None]:
    foreground_ok = _ensure_telegram_foreground_for_sms(adb=adb, serial=serial, phone_key=phone_key, logger=logger)
    if not foreground_ok:
        if logger:
            logger.info("sms_code_phase_foreground_retry phone_key=%s", phone_key)
        foreground_ok = _ensure_telegram_foreground_for_sms(adb=adb, serial=serial, phone_key=phone_key, logger=logger)
    if not foreground_ok:
        foreground_ok = _foreground_recovery_check_for_sms(
            adb=adb,
            serial=serial,
            phone_key=phone_key,
            logger=logger,
        )
        if foreground_ok and logger:
            logger.info("sms_code_phase_foreground_fallback_focus_ok phone_key=%s", phone_key)
    if logger:
        logger.info(
            "sms_code_phase_prepare_input phone_key=%s telegram_foreground=%s",
            phone_key,
            foreground_ok,
        )
    if not foreground_ok:
        if logger:
            logger.warning(
                "sms_code_phase_input_aborted_not_foreground phone_key=%s reason=%s",
                phone_key,
                "sms_code_input_app_not_foreground",
            )
        return False, "sms_code_input_app_not_foreground"
    update_account_record(
        phone_key,
        {
            "status": "TG_CODE_SUBMITTED",
            "state": "TG_CODE_SUBMITTED",
            "telegram": {"phone_entered": True, "code_requested": True, "code_submitted": True},
        },
    )
    if _enter_and_verify_code(adb, serial, code, phone_key=phone_key, logger=logger):
        return True, None
    return False, "sms_code_input_failed"


def _ensure_telegram_foreground_for_sms(*, adb: ADBClient, serial: str, phone_key: str | None, logger=None) -> bool:
    cfg = load_telegram_config()
    package = _resolve_telegram_package(phone_key, cfg.package)
    launcher = cfg.launcher_activity or f"{package}/.DefaultIcon"

    if _is_package_visible_in_dump(adb=adb, serial=serial, package=package):
        return True

    try:
        adb.shell(f"am start -W -n {launcher}", device=serial, timeout=12)
        if logger:
            logger.info("sms_code_phase_foreground am_start package=%s launcher=%s", package, launcher)
    except Exception as exc:
        if logger:
            logger.debug("sms_code_phase_foreground am_start failed: %s", exc)
        try:
            adb.shell(
                f"monkey -p {package} -c android.intent.category.LAUNCHER 1",
                device=serial,
                timeout=12,
            )
            if logger:
                logger.info("sms_code_phase_foreground monkey package=%s", package)
        except Exception as monkey_exc:
            if logger:
                logger.debug("sms_code_phase_foreground monkey failed: %s", monkey_exc)

    time.sleep(2.0)
    return _is_package_visible_in_dump(adb=adb, serial=serial, package=package)


def _foreground_recovery_check_for_sms(*, adb: ADBClient, serial: str, phone_key: str | None, logger=None) -> bool:
    cfg = load_telegram_config()
    package = _resolve_telegram_package(phone_key, cfg.package)
    launcher = cfg.launcher_activity or f"{package}/.DefaultIcon"

    if _is_package_visible_in_dump(adb=adb, serial=serial, package=package):
        return True

    try:
        adb.shell(f"monkey -p {package} -c android.intent.category.LAUNCHER 1", device=serial, timeout=10)
    except Exception:
        pass
    time.sleep(1.0)
    if _is_package_visible_in_dump(adb=adb, serial=serial, package=package):
        return True

    try:
        adb.shell(f"am start -W -n {launcher}", device=serial, timeout=10)
    except Exception:
        pass
    time.sleep(1.0)
    return _is_package_visible_in_dump(adb=adb, serial=serial, package=package)


def _resolve_telegram_package(phone_key: str | None, default_package: str) -> str:
    current = load_current_account_record() or {}
    current_phone = current.get("phone_key")
    if phone_key and current_phone and current_phone == phone_key:
        pkg = (current.get("telegram") or {}).get("package")
        if pkg:
            return pkg
    return default_package or "org.telegram.messenger"


def _is_package_visible_in_dump(*, adb: ADBClient, serial: str, package: str) -> bool:
    package_low = (package or "").lower()
    if not package_low:
        return False
    try:
        adb.shell("uiautomator dump /sdcard/tg_sms_phase_focus.xml", device=serial, timeout=8)
        xml = adb.shell("cat /sdcard/tg_sms_phase_focus.xml", device=serial, timeout=8) or ""
        if package_low in xml.lower():
            return True
    except Exception:
        pass

    for cmd in ("dumpsys window windows", "dumpsys activity activities"):
        try:
            out = adb.shell(cmd, device=serial, timeout=8) or ""
        except Exception:
            continue
        out_low = out.lower()
        if package_low in out_low:
            return True
        if "mcurrentfocus" in out_low and "org.telegram.messenger" in out_low:
            return True
        if "mresumedactivity" in out_low and "org.telegram.messenger" in out_low:
            return True
    return False


def _focus_code_field(adb: ADBClient, serial: str, logger=None) -> bool:
    # Best-effort tap to ensure focus on code input.
    try:
        adb.shell("input tap 540 900", device=serial, timeout=6)
        time.sleep(0.4)
        return True
    except subprocess.TimeoutExpired as exc:
        if logger:
            logger.warning("sms_code_phase_adb_timeout step=focus_code_field error=%s", exc)
        return False
    except Exception as exc:
        if logger:
            logger.debug("focus tap failed: %s", exc)
        return False


def _type_code(adb: ADBClient, serial: str, code: str, logger=None) -> bool:
    code = str(code)
    if not code:
        return False
    try:
        # ensure focus and clear existing digits
        adb.shell("input keyevent 122", device=serial, timeout=6)  # MOVE_HOME
        for _ in range(12):
            adb.shell("input keyevent 67", device=serial, timeout=4)  # DEL/BACKSPACE
        time.sleep(0.2)

        # type digit-by-digit to reduce drop risk
        for ch in code:
            adb.shell(f"input text {ch}", device=serial, timeout=4)
            time.sleep(0.15)

        adb.shell("input keyevent 66", device=serial, timeout=6)  # ENTER
        time.sleep(0.8)
        if logger:
            logger.info("Entered SMS code into Telegram.")
        return True
    except subprocess.TimeoutExpired as exc:
        if logger:
            logger.warning("sms_code_phase_adb_timeout step=type_code error=%s", exc)
        return False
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
            {
                "status": "TG_LOGGED_IN",
                "state": "TG_LOGGED_IN",
                "telegram": {"logged_in": True, "profile_first_name": name},
            },
        )
    return True


def _random_first_name() -> str:
    names = [
        "Alex", "Sam", "Max", "Mike", "Mia", "Ava", "Noah", "Liam", "Eli", "Zoe",
        "Finn", "Ivy", "Remy", "Luna", "Kai", "Tess", "Nora", "Otis", "Ruby", "Theo",
        "Arlo", "Cleo", "Iris", "Gia", "Hugo", "Iris", "Jack", "Kira", "Owen", "Sloane"
    ]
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


def _detect_telegram_home_markers(adb: ADBClient, serial: str, logger=None) -> bool:
    """
    Best-effort detection of Telegram home/chat list surfaces after successful code submit.
    """
    home_markers = [
        "chats",
        "search",
        "new message",
        "settings",
        "contacts",
        "archived chats",
        "saved messages",
        "calls",
    ]
    strong_markers = {"new message", "settings", "contacts", "saved messages", "archived chats"}
    code_markers = {
        "enter code",
        "verification code",
        "confirmation code",
        "login code",
        "sms code",
        "activation code",
    }
    try:
        adb.shell("uiautomator dump /sdcard/tg_home_after_code.xml", device=serial)
        xml = (adb.shell("cat /sdcard/tg_home_after_code.xml", device=serial) or "").lower()
    except Exception as exc:
        if logger:
            logger.debug("telegram home detect failed: %s", exc)
        return False

    hits = [m for m in home_markers if m in xml]
    has_code_markers = any(marker in xml for marker in code_markers)
    strong_hit = any(marker in hits for marker in strong_markers)
    found = (len(hits) >= 2 or strong_hit) and not has_code_markers
    if found and logger:
        logger.info("Detected Telegram home/chat markers after code submit: hits=%s", hits[:4])
    return found


def _detect_post_login_continue_allow_marker(adb: ADBClient, serial: str, logger=None) -> str | None:
    """
    Detect common post-login popups (Continue/Allow) that indicate Telegram advanced
    beyond the code-entry step.
    """
    code_markers = {
        "enter code",
        "verification code",
        "confirmation code",
        "login code",
        "sms code",
        "activation code",
    }
    try:
        adb.shell("uiautomator dump /sdcard/tg_post_login_popup.xml", device=serial)
        xml = (adb.shell("cat /sdcard/tg_post_login_popup.xml", device=serial) or "").lower()
    except Exception as exc:
        if logger:
            logger.debug("post-login popup detect failed: %s", exc)
        return None

    if any(marker in xml for marker in code_markers):
        return None

    if "continue" in xml:
        return "continue_prompt"

    allow_context = (
        "telegram would like to" in xml
        or "while using the app" in xml
        or "only this time" in xml
        or "don't allow" in xml
        or ("notifications" in xml and "allow" in xml)
        or ("contacts" in xml and "allow" in xml)
        or ("photos" in xml and "allow" in xml)
        or ("files and media" in xml and "allow" in xml)
    )
    if "allow" in xml and allow_context:
        return "allow_prompt"
    return None


def _is_still_on_code_screen(adb: ADBClient, serial: str, logger=None) -> bool:
    markers = [
        "enter code",
        "verification code",
        "confirmation code",
        "login code",
        "sms code",
        "activation code",
        "we've sent an sms",
    ]
    try:
        adb.shell("uiautomator dump /sdcard/tg_code_screen_state.xml", device=serial)
        xml = (adb.shell("cat /sdcard/tg_code_screen_state.xml", device=serial) or "").lower()
        return any(marker in xml for marker in markers)
    except Exception as exc:
        if logger:
            logger.debug("code screen detect failed: %s", exc)
        return False


def _detect_code_submission_error(adb: ADBClient, serial: str, logger=None) -> bool:
    markers = [
        "invalid code",
        "wrong code",
        "code is invalid",
        "expired code",
        "incorrect code",
    ]
    try:
        adb.shell("uiautomator dump /sdcard/tg_code_error.xml", device=serial)
        xml = (adb.shell("cat /sdcard/tg_code_error.xml", device=serial) or "").lower()
        found = any(marker in xml for marker in markers)
        if found and logger:
            logger.info("Detected Telegram code submission error marker.")
        return found
    except Exception as exc:
        if logger:
            logger.debug("code error detect failed: %s", exc)
        return False


def _enter_and_verify_code(adb: ADBClient, serial: str, code: str, phone_key: str | None = None, logger=None) -> bool:
    def _mark_success(marker: str) -> bool:
        if logger:
            logger.info("telegram_post_code_success_marker=%s", marker)
        if phone_key:
            update_account_record(
                phone_key,
                {
                    "status": "TG_LOGGED_IN",
                    "state": "TG_LOGGED_IN",
                    "telegram": {"logged_in": True, "code_received": True, "code_submitted": True},
                },
            )
        return True

    if not _focus_code_field(adb, serial, logger):
        return False
    if not _type_code(adb, serial, code, logger):
        return False

    if logger:
        logger.info("telegram_code_submit: waiting for post-submit state transitions...")
        logger.info("telegram_post_code_state_check_start")

    # Post-submit: prioritize real next-step surfaces before checking if code still exists in field.
    transition_deadline = time.time() + 8.0
    saw_code_screen = False
    while time.time() < transition_deadline:
        if _detect_profile_info(adb, serial, logger):
            if logger:
                logger.info("telegram_post_code_success_marker=profile_info")
            return _handle_profile_info(adb, serial, phone_key=phone_key, logger=logger)

        popup_marker = _detect_post_login_continue_allow_marker(adb, serial, logger)
        if popup_marker:
            return _mark_success(popup_marker)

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

        if _detect_telegram_home_markers(adb, serial, logger):
            return _mark_success("home_markers")

        if _detect_code_submission_error(adb, serial, logger):
            return False

        on_code_screen = _is_still_on_code_screen(adb, serial, logger)
        saw_code_screen = saw_code_screen or on_code_screen
        if not on_code_screen:
            # No code screen and no error marker usually means Telegram advanced.
            if logger:
                logger.info("telegram_code_submit: code screen no longer visible; treating as successful advance.")
            return _mark_success("code_screen_gone")

        time.sleep(1.0)

    # Final checks after transition window.
    if _detect_profile_info(adb, serial, logger):
        if logger:
            logger.info("telegram_post_code_success_marker=profile_info")
        return _handle_profile_info(adb, serial, phone_key=phone_key, logger=logger)

    popup_marker = _detect_post_login_continue_allow_marker(adb, serial, logger)
    if popup_marker:
        return _mark_success(popup_marker)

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

    if _detect_telegram_home_markers(adb, serial, logger):
        return _mark_success("home_markers")

    if saw_code_screen:
        # Diagnostic only. Absence of digits must not be treated as immediate failure.
        field_has_code = _verify_code_present(adb, serial, code, logger)
        if logger:
            logger.info("telegram_code_submit: still on code screen after wait; code_field_has_digits=%s", field_has_code)
            logger.info("telegram_post_code_still_on_code_screen")
        # Telegram can transition a bit late on some devices. Give a grace window
        # even if the input field still shows digits.
        grace_deadline = time.time() + 5.0
        while time.time() < grace_deadline:
            if _detect_profile_info(adb, serial, logger):
                if logger:
                    logger.info("telegram_post_code_success_marker=profile_info")
                return _handle_profile_info(adb, serial, phone_key=phone_key, logger=logger)

            popup_marker = _detect_post_login_continue_allow_marker(adb, serial, logger)
            if popup_marker:
                return _mark_success(popup_marker)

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

            if _detect_telegram_home_markers(adb, serial, logger):
                return _mark_success("home_markers")

            if not _is_still_on_code_screen(adb, serial, logger):
                if logger:
                    logger.info(
                        "telegram_code_submit: code screen disappeared during grace window; treating as success."
                    )
                return _mark_success("code_screen_gone_grace")
            time.sleep(0.8)
        if logger:
            logger.info("telegram_post_code_final_reason=sms_code_input_failed")
        return False

    # Ambiguous but no clear failure marker.
    if logger:
        logger.info("telegram_code_submit: ambiguous post-submit state without code screen; treating as success.")
    return _mark_success("ambiguous_no_code_screen")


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
