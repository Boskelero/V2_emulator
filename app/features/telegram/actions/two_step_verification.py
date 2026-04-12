from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from app.features.fivesim.storage import (
    ACCOUNTS_ACTIVE_DIR,
    ACCOUNTS_FAILED_DIR,
    load_current_account_record,
    update_account_record,
)
from app.features.telegram.config import load_telegram_config

try:  # Python 3.11+
    import tomllib  # type: ignore
except ModuleNotFoundError:  # pragma: no cover - fallback for 3.10
    try:
        import tomli as tomllib  # type: ignore
    except ModuleNotFoundError:  # pragma: no cover
        tomllib = None  # type: ignore


def enable_two_step_verification(
    *,
    adb,
    serial,
    logger=None,
    phone_key=None,
    password=None,
    hint=None,
) -> tuple[bool, str | None]:
    """
    Enable Telegram Two-Step Verification using a deterministic coordinate flow.
    Manual-action feature; best effort with clear logging and account state persistence.
    """
    if not adb or not serial:
        return False, "no_adb_or_serial"

    resolved_phone_key = _resolve_phone_key(phone_key)
    used_password = _resolve_two_step_password(phone_key=resolved_phone_key, explicit_password=password, logger=logger)
    used_hint = (hint or "").strip() or "number"

    if logger:
        logger.info(
            "telegram_2fa_started phone_key=%s password_source=%s hint=%s",
            resolved_phone_key,
            "explicit_or_stored_or_config_or_default",
            used_hint,
        )

    try:
        if not _ensure_telegram_foreground(adb=adb, serial=serial, logger=logger):
            reason = "telegram_not_foreground"
            _persist_two_step_state(
                phone_key=resolved_phone_key,
                enabled=False,
                used_password=used_password,
                error=reason,
                hint=used_hint,
                logger=logger,
            )
            return False, reason

        # Step 2: 3 dots
        _tap(adb, serial, 660, 1787, logger, "2FA: open menu (3 dots)")
        time.sleep(0.9)

        # Step 3: Privacy & Security
        _tap(adb, serial, 550, 1120, logger, "2FA: tap Privacy & Security")
        time.sleep(1.0)
        _log_stage_detection(adb, serial, logger, "privacy_security", ["Privacy", "Security"])

        # Step 4: Two-Step Verification
        _tap(adb, serial, 550, 440, logger, "2FA: tap Two-Step Verification")
        time.sleep(1.0)
        _log_stage_detection(adb, serial, logger, "two_step_screen", ["Two-Step Verification", "Set Password"])
        already_enabled_marker = _detect_two_step_already_enabled(adb=adb, serial=serial, logger=logger)
        if already_enabled_marker:
            if logger:
                logger.info("telegram_2fa_already_enabled marker=%s", already_enabled_marker)
            _persist_two_step_enabled_skip(
                phone_key=resolved_phone_key,
                error=None,
                logger=logger,
            )
            return True, None

        # Step 5: Set Password
        _tap(adb, serial, 550, 1700, logger, "2FA: tap Set Password")
        time.sleep(1.0)
        _log_stage_detection(adb, serial, logger, "create_password", ["Create a password", "Password", "Set Password"])

        # Step 6: Enter password
        _tap(adb, serial, 550, 850, logger, "2FA: focus password field")
        _clear_input(adb, serial)
        _type_text(adb, serial, used_password)
        time.sleep(0.5)

        # Step 7: Submit
        _tap(adb, serial, 950, 1800, logger, "2FA: submit password")
        time.sleep(0.9)

        # Step 8: Re-enter password
        _tap(adb, serial, 550, 850, logger, "2FA: focus password re-entry field")
        _clear_input(adb, serial)
        _type_text(adb, serial, used_password)
        time.sleep(0.5)

        # Step 9: Submit
        _tap(adb, serial, 950, 1800, logger, "2FA: submit password re-entry")
        time.sleep(1.0)
        _log_stage_detection(adb, serial, logger, "hint_screen", ["Hint", "Hint for your password"])

        # Step 10: Enter hint
        _tap(adb, serial, 550, 620, logger, "2FA: focus hint field")
        _clear_input(adb, serial)
        _type_text(adb, serial, used_hint)
        time.sleep(0.4)

        # Step 11: Submit
        _tap(adb, serial, 950, 1800, logger, "2FA: submit hint")
        time.sleep(1.0)
        _log_stage_detection(adb, serial, logger, "recovery_email_screen", ["Recovery email", "Your email", "Add an email"])

        # Step 12: Skip email (arrow)
        _tap(adb, serial, 950, 1800, logger, "2FA: skip email (right arrow)")
        time.sleep(0.8)

        # Step 13: Skip (left)
        _tap(adb, serial, 125, 1800, logger, "2FA: skip email (left skip)")
        time.sleep(0.8)

        # Step 14: Approve skip warning popup
        _tap(adb, serial, 895, 1290, logger, "2FA: approve skip warning")
        time.sleep(6.5)
        _log_stage_detection(
            adb,
            serial,
            logger,
            "post_submit_settle",
            ["Two-Step Verification", "Password is set", "Return to Settings"],
        )

        # Step 15: Return to settings
        _log_stage_detection(adb, serial, logger, "two_step_success", ["Two-Step Verification", "Return to Settings", "Password is set"])
        _tap(adb, serial, 550, 1700, logger, "2FA: return to settings")
        time.sleep(1.5)

        # Final navigation back to Telegram home (Chats)
        # Step 16: Back arrow (top-left)
        _tap(adb, serial, 80, 155, logger, "2FA: back arrow 1")
        time.sleep(0.7)

        # Step 17: Back arrow again
        _tap(adb, serial, 80, 155, logger, "2FA: back arrow 2")
        time.sleep(0.7)

        # Step 18: Chats tab (bottom-left)
        _tap(adb, serial, 170, 1800, logger, "2FA: open Chats tab")
        time.sleep(0.9)

        returned_home = _verify_returned_home(adb=adb, serial=serial, logger=logger)
        if logger:
            logger.info("telegram_2fa_returned_home=%s", returned_home)

        _persist_two_step_state(
            phone_key=resolved_phone_key,
            enabled=True,
            used_password=used_password,
            error=None,
            hint=used_hint,
            logger=logger,
        )
        if logger:
            logger.info("telegram_2fa_completed phone_key=%s", resolved_phone_key)
        return True, None
    except Exception as exc:
        reason = f"two_step_exception:{exc}"
        _persist_two_step_state(
            phone_key=resolved_phone_key,
            enabled=False,
            used_password=used_password,
            error=reason,
            hint=used_hint,
            logger=logger,
        )
        if logger:
            logger.warning("telegram_2fa_failed phone_key=%s reason=%s", resolved_phone_key, reason)
        return False, reason


def _resolve_phone_key(phone_key: str | None) -> str | None:
    if phone_key:
        return phone_key
    current = load_current_account_record() or {}
    return current.get("phone_key")


def _resolve_two_step_password(*, phone_key: str | None, explicit_password: str | None, logger=None) -> str:
    if explicit_password and str(explicit_password).strip():
        return str(explicit_password).strip()

    account = _load_account_record(phone_key)
    from_account = (
        ((account.get("telegram") or {}).get("two_step_password") if account else None)
        or (account.get("telegram_two_step_password") if account else None)
    )
    if from_account and str(from_account).strip():
        return str(from_account).strip()

    from_env = (os.environ.get("TELEGRAM_2FA_PASSWORD") or "").strip()
    if from_env:
        return from_env

    from_cfg = _load_password_from_toml()
    if from_cfg:
        return from_cfg

    if logger:
        logger.info("telegram_2fa_password_fallback default=1111")
    return "1111"


def _load_account_record(phone_key: str | None) -> dict:
    current = load_current_account_record() or {}
    if not phone_key:
        return current
    if current.get("phone_key") == phone_key:
        return current

    for base in (ACCOUNTS_ACTIVE_DIR, ACCOUNTS_FAILED_DIR):
        path = Path(base) / f"{phone_key}.json"
        if not path.exists():
            continue
        try:
            import json

            return json.loads(path.read_text(encoding="utf-8") or "{}")
        except Exception:
            continue
    return current


def _load_password_from_toml() -> str | None:
    if tomllib is None:
        return None
    path = Path("config/telegram.toml")
    if not path.exists():
        return None
    try:
        content = path.read_bytes()
        if content.startswith(b"\xef\xbb\xbf"):
            content = content[3:]
        data = tomllib.loads(content.decode("utf-8"))  # type: ignore[arg-type]
    except Exception:
        return None
    for key in ("two_step_password", "telegram_two_step_password", "default_two_step_password"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _ensure_telegram_foreground(*, adb, serial: str, logger=None) -> bool:
    pkg = load_telegram_config().package or "org.telegram.messenger"
    if _is_pkg_visible(adb, serial, pkg):
        return True

    # adb launch attempts
    try:
        adb.shell(f"am start -n {pkg}/.DefaultIcon", device=serial)
        time.sleep(1.5)
    except Exception as exc:
        if logger:
            logger.debug("telegram_2fa am start failed: %s", exc)

    if _is_pkg_visible(adb, serial, pkg):
        return True

    try:
        adb.shell(f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1", device=serial)
        time.sleep(1.8)
    except Exception as exc:
        if logger:
            logger.debug("telegram_2fa monkey start failed: %s", exc)

    visible = _is_pkg_visible(adb, serial, pkg)
    if logger:
        logger.info("telegram_2fa_foreground visible=%s pkg=%s", visible, pkg)
    return visible


def _is_pkg_visible(adb, serial: str, pkg: str) -> bool:
    try:
        adb.shell("uiautomator dump /sdcard/tg_2fa_focus.xml", device=serial)
        xml = adb.shell("cat /sdcard/tg_2fa_focus.xml", device=serial) or ""
        return pkg in xml
    except Exception:
        return False


def _tap(adb, serial: str, x: int, y: int, logger=None, label: str = "tap") -> None:
    try:
        adb.shell(f"input tap {x} {y}", device=serial)
        if logger:
            logger.info("%s at %s,%s", label, x, y)
    except Exception as exc:
        if logger:
            logger.warning("%s failed at %s,%s: %s", label, x, y, exc)
        raise


def _clear_input(adb, serial: str) -> None:
    adb.shell("input keyevent 123", device=serial)  # MOVE_END
    for _ in range(24):
        adb.shell("input keyevent 67", device=serial)  # DEL


def _type_text(adb, serial: str, value: str) -> None:
    if not value:
        return
    adb.shell(f"input text {_encode_adb_text(value)}", device=serial)


def _encode_adb_text(value: str) -> str:
    return value.replace(" ", "%s")


def _log_stage_detection(adb, serial: str, logger, stage: str, markers: list[str]) -> bool:
    if not logger:
        return False
    try:
        adb.shell(f"uiautomator dump /sdcard/tg_2fa_{stage}.xml", device=serial)
        xml = (adb.shell(f"cat /sdcard/tg_2fa_{stage}.xml", device=serial) or "").lower()
    except Exception as exc:
        logger.debug("telegram_2fa stage=%s dump failed: %s", stage, exc)
        return False

    matched = next((m for m in markers if m.lower() in xml), None)
    logger.info("telegram_2fa_stage stage=%s detected=%s marker=%s", stage, bool(matched), matched or "none")
    return bool(matched)


def _verify_returned_home(*, adb, serial: str, logger=None) -> bool:
    try:
        adb.shell("uiautomator dump /sdcard/tg_2fa_home.xml", device=serial)
        xml = (adb.shell("cat /sdcard/tg_2fa_home.xml", device=serial) or "").lower()
    except Exception as exc:
        if logger:
            logger.debug("telegram_2fa home check dump failed: %s", exc)
        return False

    has_chats = "chats" in xml
    has_search_chats = "search chats" in xml
    if logger:
        logger.info(
            "telegram_2fa_home_markers chats=%s search_chats=%s",
            has_chats,
            has_search_chats,
        )
    return has_chats or has_search_chats


def _detect_two_step_already_enabled(*, adb, serial: str, logger=None) -> str | None:
    markers = [
        "Change Password",
        "Disable Password",
        "Set Recovery Email",
        "You have enabled Two-Step verification",
    ]
    try:
        adb.shell("uiautomator dump /sdcard/tg_2fa_already_enabled.xml", device=serial)
        xml = (adb.shell("cat /sdcard/tg_2fa_already_enabled.xml", device=serial) or "").lower()
    except Exception as exc:
        if logger:
            logger.debug("telegram_2fa already-enabled check failed: %s", exc)
        return None

    matched = next((m for m in markers if m.lower() in xml), None)
    if logger:
        logger.info("telegram_2fa_already_enabled_check detected=%s marker=%s", bool(matched), matched or "none")
    return matched


def _persist_two_step_state(
    *,
    phone_key: str | None,
    enabled: bool,
    used_password: str,
    error: str | None,
    hint: str,
    logger=None,
) -> None:
    if not phone_key:
        return
    try:
        update_account_record(
            phone_key,
            {
                "telegram": {
                    "two_step_enabled": enabled,
                    "two_step_password": used_password,
                    "two_step_hint": hint,
                    "two_step_last_error": error,
                    "two_step_updated_at": datetime.now(timezone.utc).isoformat(),
                }
            },
        )
    except Exception as exc:
        if logger:
            logger.debug("telegram_2fa persistence failed: %s", exc)


def _persist_two_step_enabled_skip(*, phone_key: str | None, error: str | None, logger=None) -> None:
    if not phone_key:
        return
    try:
        update_account_record(
            phone_key,
            {
                "telegram": {
                    "two_step_enabled": True,
                    "two_step_last_error": error,
                    "two_step_updated_at": datetime.now(timezone.utc).isoformat(),
                }
            },
        )
    except Exception as exc:
        if logger:
            logger.debug("telegram_2fa skip persistence failed: %s", exc)
