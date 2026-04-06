from __future__ import annotations

import time
from datetime import datetime, timezone

from .starter import start_page_stub, open_and_submit_phone, enter_confirmation_code
from .api_form import api_form_stub
from app.features.fivesim.storage import load_current_account_record, update_account_record
from app.features.telegram.installer import launch_telegram, load_telegram_config
from app.features.telegram.flow.mytelegram_code import fetch_login_code_from_telegram
from app.features.telegram.session import create_session


def start_my_telegram_flow(*, backend=None, instance_name=None, adb=None, serial=None, logger=None) -> bool:
    """
    Thin controller: open my.telegram.org, submit the active account phone, wait for confirmation,
    then switch to Telegram when the confirmation message is detected.
    """
    account = load_current_account_record()
    if not account:
        print("No active account found. Activate 5sim first.")
        return False
    phone_number = account.get("phone_number")
    phone_key = account.get("phone_key")
    tg_pkg = (account.get("telegram") or {}).get("package") or "org.telegram.messenger"

    # Clear stale confirmation code at start of flow
    update_account_record(
        phone_key,
        {
            "my_telegram": {
                **(account.get("my_telegram", {}) if account else {}),
                "confirmation_code": None,
                "confirmation_code_received": False,
            }
        },
    )

    print("Starting my.telegram configuration...")
    print(f"Loaded active account: {phone_number}")
    start_page_stub(logger=logger)

    url = "https://my.telegram.org/"
    if not adb or not serial:
        print("No ADB device available; cannot open browser.")
        return False

    try:
        ok, reason = open_and_submit_phone(url, phone_number, adb=adb, serial=serial, logger=logger)
    except Exception as exc:
        if logger:
            logger.warning("Failed to open browser: %s", exc)
        print("Could not open browser; please open it manually.")
        return False

    if not ok:
        print("my.telegram: confirmation code not detected.")
        if logger:
            logger.info("my.telegram confirmation missing (reason=%s)", reason)
        return False

    print("my.telegram: confirmation code detected. Switching to Telegram...")
    _launch_telegram(backend=backend, instance_name=instance_name, adb=adb, serial=serial, package=tg_pkg, logger=logger)

    print("Telegram: opening official Telegram chat...")
    ok_code, code, reason = fetch_login_code_from_telegram(adb=adb, serial=serial, phone_key=phone_key, logger=logger)
    if not ok_code or not code:
        print("Telegram: could not extract login code.")
        if logger:
            logger.info("login code fetch failed: %s", reason)
        return False

    # Persist code in account JSON (belt-and-suspenders)
    _store_confirmation_code(phone_key, code)

    print("Telegram: login code extracted.")

    # Run API form on the same device context
    ok_api = api_form_stub(adb=adb, serial=serial, logger=logger)
    if not ok_api:
        print("ERROR: my.telegram API creation failed.")
        return False

    # Create Pyrogram session using existing session creator (provider pyrogram)
    sess_logger = logger.getChild("session") if logger else None
    ok_sess = create_session(provider="pyrogram", logger=sess_logger)
    if not ok_sess:
        print("ERROR: Pyrogram session creation failed.")
        return False

    print("[+] my.telegram configured successfully")
    print("[+] API ID and API HASH saved")
    print("We have generated a Pyrogram session for you, Sir.")
    return True


def _launch_telegram(*, backend, instance_name, adb, serial, package: str, logger=None) -> None:
    """
    Reuse Telegram launcher when backend is available; otherwise fire a simple adb launch.
    """
    if backend and instance_name:
        try:
            launch_telegram(
                backend=backend,
                instance_name=instance_name,
                config=load_telegram_config(),
                serial=serial,
                logger=logger,
                package_override=package,
            )
            return
        except Exception as exc:
            if logger:
                logger.warning("Telegram launch via helper failed, falling back to adb: %s", exc)

    try:
        adb.shell(f"monkey -p {package} -c android.intent.category.LAUNCHER 1", device=serial)
    except Exception as exc:
        if logger:
            logger.warning("Telegram monkey launch failed: %s", exc)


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
