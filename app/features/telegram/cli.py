from __future__ import annotations

from app.features.telegram import (
    ensure_telegram_installed,
    is_telegram_installed,
    launch_telegram,
    load_telegram_config,
)
from app.features.telegram.actions.two_step_verification import enable_two_step_verification
from app.features.telegram.actions.username_setup import set_telegram_username
from app.features.telegram.actions.clear_chats import clear_all_telegram_chats
from app.features.fivesim.storage import load_current_account_record
from app.features.telegram.flow.controller import start_controller


class TelegramMenu:
    def __init__(self, parent_menu):
        self.parent = parent_menu  # to reuse helpers like proxy gate / device manager

    def show(self):
        while True:
            print("\n=== Telegram Tools ===")
            print("1) Install/open Telegram [requires proxy ready]")
            print("2) Clear all chats")
            print("3) Edit profile name")
            print("4) Enable Two-Step Verification")
            print("5) Set username")
            print("q) Back")
            choice = input("Select: ").strip().lower()
            if choice == "1":
                self.install_open()
            elif choice == "2":
                self.clear_all_chats()
            elif choice == "3":
                print("[i] Edit profile name is not implemented yet.")
            elif choice == "4":
                self.enable_two_step()
            elif choice == "5":
                self.set_username()
            elif choice in {"q", "quit", "back"}:
                return
            else:
                print("Invalid selection.")

    def install_open(self):
        backend = self.parent.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return False

        instance_name = self.parent.config.ldplayer.default_instance
        if not instance_name:
            print("ERROR: No LDPlayer instance configured.")
            return False

        tg_logger = self.parent.logger.getChild("telegram")
        tg_cfg = load_telegram_config()

        serial = self.parent._require_proxy_ready(backend, instance_name, tg_cfg, tg_logger)
        if not serial:
            return False

        already_installed = is_telegram_installed(backend=backend, serial=serial, config=tg_cfg, logger=tg_logger)
        ok = ensure_telegram_installed(
            backend=backend,
            instance_name=instance_name,
            config=tg_cfg,
            serial=serial,
            logger=tg_logger,
            launch_after=True,
            force_reinstall=True,
        )
        if not ok:
            print("ERROR: Telegram install failed.")
            return False

        serial = getattr(backend, "last_started_serial", None) or self.parent._get_any_serial(backend)
        success, err = start_controller(adb=backend.adb, serial=serial, logger=tg_logger)
        if success:
            print("Telegram ready: SMS code screen detected.")
        else:
            print(f"Telegram failed: {err or 'unknown error'}.")
        return success

    def enable_two_step(self):
        backend = self.parent.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return False

        instance_name = self.parent.config.ldplayer.default_instance
        if not instance_name:
            print("ERROR: No LDPlayer instance configured.")
            return False

        tg_logger = self.parent.logger.getChild("telegram").getChild("two_step")
        tg_cfg = load_telegram_config()

        serial = self.parent._get_any_serial(backend) or self.parent._ensure_ldplayer_serial(backend, instance_name)
        if not serial:
            print("ERROR: No ADB device available.")
            return False

        if not is_telegram_installed(backend=backend, serial=serial, config=tg_cfg, logger=tg_logger):
            print("Telegram is not installed. Run option 1 first.")
            return False

        try:
            launch_telegram(
                backend=backend,
                instance_name=instance_name,
                config=tg_cfg,
                serial=serial,
                logger=tg_logger,
            )
        except Exception as exc:
            tg_logger.debug("telegram launch before 2FA failed: %s", exc)

        serial = getattr(backend, "last_started_serial", None) or self.parent._get_any_serial(backend) or serial
        account = load_current_account_record() or {}
        phone_key = account.get("phone_key")

        ok, reason = enable_two_step_verification(
            adb=backend.adb,
            serial=serial,
            logger=tg_logger,
            phone_key=phone_key,
        )
        if ok:
            print("Telegram Two-Step Verification enabled successfully.")
        else:
            print(f"Telegram Two-Step Verification failed: {reason or 'unknown error'}.")
        return ok

    def set_username(self):
        backend = self.parent.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return False

        instance_name = self.parent.config.ldplayer.default_instance
        if not instance_name:
            print("ERROR: No LDPlayer instance configured.")
            return False

        tg_logger = self.parent.logger.getChild("telegram").getChild("username")
        tg_cfg = load_telegram_config()

        serial = self.parent._get_any_serial(backend) or self.parent._ensure_ldplayer_serial(backend, instance_name)
        if not serial:
            print("ERROR: No ADB device available.")
            return False

        if not is_telegram_installed(backend=backend, serial=serial, config=tg_cfg, logger=tg_logger):
            print("Telegram is not installed. Run option 1 first.")
            return False

        try:
            launch_telegram(
                backend=backend,
                instance_name=instance_name,
                config=tg_cfg,
                serial=serial,
                logger=tg_logger,
            )
        except Exception as exc:
            tg_logger.debug("telegram launch before username setup failed: %s", exc)

        serial = getattr(backend, "last_started_serial", None) or self.parent._get_any_serial(backend) or serial
        account = load_current_account_record() or {}
        phone_key = account.get("phone_key")

        ok, reason = set_telegram_username(
            adb=backend.adb,
            serial=serial,
            logger=tg_logger,
            phone_key=phone_key,
            max_attempts=3,
        )
        if ok:
            print("Telegram username set successfully.")
        else:
            print(f"Telegram username setup failed: {reason or 'unknown error'}.")
        return ok

    def clear_all_chats(self):
        backend = self.parent.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return False

        instance_name = self.parent.config.ldplayer.default_instance
        if not instance_name:
            print("ERROR: No LDPlayer instance configured.")
            return False

        tg_logger = self.parent.logger.getChild("telegram").getChild("clear_chats")
        tg_cfg = load_telegram_config()

        serial = self.parent._get_any_serial(backend) or self.parent._ensure_ldplayer_serial(backend, instance_name)
        if not serial:
            print("ERROR: No ADB device available.")
            return False

        if not is_telegram_installed(backend=backend, serial=serial, config=tg_cfg, logger=tg_logger):
            print("Telegram is not installed. Run option 1 first.")
            return False

        try:
            launch_telegram(
                backend=backend,
                instance_name=instance_name,
                config=tg_cfg,
                serial=serial,
                logger=tg_logger,
            )
        except Exception as exc:
            tg_logger.debug("telegram launch before clear chats failed: %s", exc)

        serial = getattr(backend, "last_started_serial", None) or self.parent._get_any_serial(backend) or serial
        account = load_current_account_record() or {}
        phone_key = account.get("phone_key")

        ok, reason = clear_all_telegram_chats(
            adb=backend.adb,
            serial=serial,
            logger=tg_logger,
            phone_key=phone_key,
            max_deletions=200,
        )
        if ok:
            print("Telegram chats cleared successfully.")
        else:
            print(f"Telegram clear chats failed: {reason or 'unknown error'}.")
        return ok
