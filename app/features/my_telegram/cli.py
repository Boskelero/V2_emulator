from __future__ import annotations

from app.features.my_telegram.controller import start_my_telegram_flow
from app.features.my_telegram.api_form import api_form_stub
from app.features.my_telegram.http_fallback import run_http_fallback
from app.features.my_telegram_local_browser.cli import (
    run_local_browser_mytelegram_create_api_cli,
    run_local_browser_mytelegram_login_cli,
)


class MyTelegramMenu:
    def __init__(self, parent_menu):
        self.parent = parent_menu

    def show(self):
        while True:
            print("\n=== MyTelegram Tools ===")
            print("1) Login to my.telegram")
            print("2) Set API title and short")
            print("3) HTTP fallback")
            print("4) Local Browser Login")
            print("5) Local Browser Create API")
            print("q) Back")
            choice = input("Select: ").strip().lower()
            if choice == "1":
                self.login_my_telegram()
            elif choice == "2":
                self.set_api_title_short()
            elif choice == "3":
                self.http_fallback()
            elif choice == "4":
                self.local_browser_login()
            elif choice == "5":
                self.local_browser_create_api()
            elif choice in {"q", "quit", "back"}:
                return
            else:
                print("Invalid selection.")

    def login_my_telegram(self):
        backend = self.parent.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return False

        instance_name = self.parent.config.ldplayer.default_instance
        if not instance_name:
            print("ERROR: No LDPlayer instance configured.")
            return False

        serial = self.parent._get_any_serial(backend) or self.parent._ensure_ldplayer_serial(backend, instance_name)

        logger = self.parent.logger.getChild("my_telegram")
        ok = start_my_telegram_flow(
            backend=backend,
            instance_name=instance_name,
            adb=backend.adb,
            serial=serial,
            logger=logger,
        )
        if ok:
            print("Logged into my.telegram (login phase complete).")
        else:
            print("my.telegram login was skipped or failed.")
        return ok

    def set_api_title_short(self):
        backend = self.parent.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return False

        instance_name = self.parent.config.ldplayer.default_instance
        if not instance_name:
            print("ERROR: No LDPlayer instance configured.")
            return False

        serial = self.parent._get_any_serial(backend) or self.parent._ensure_ldplayer_serial(backend, instance_name)
        if not serial:
            print("ERROR: No ADB device available. Launch LDPlayer and retry.")
            return False

        logger = self.parent.logger.getChild("my_telegram.api")
        ok, reason = api_form_stub(adb=backend.adb, serial=serial, logger=logger)
        if ok:
            print("my.telegram API title/short flow completed.")
        else:
            print(f"my.telegram API title/short flow failed (reason={reason or 'unknown'}).")
        return ok

    def http_fallback(self):
        logger = self.parent.logger.getChild("my_telegram.http")
        ok, msg = run_http_fallback(logger=logger)
        if ok:
            print(f"HTTP fallback succeeded: {msg or ''}".strip())
        else:
            print(f"HTTP fallback failed: {msg or 'unknown'}")
        return ok

    def local_browser_login(self):
        return run_local_browser_mytelegram_login_cli(self.parent)

    def local_browser_create_api(self):
        return run_local_browser_mytelegram_create_api_cli(self.parent)
