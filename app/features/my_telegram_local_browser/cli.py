from __future__ import annotations

from app.features.my_telegram_local_browser.controller import (
    run_local_browser_create_api_flow,
    run_local_browser_login_flow,
)
from app.features.my_telegram_local_browser.browser_launcher import (
    PLAYWRIGHT_INSTALL_HINT,
    check_local_browser_dependencies,
)


def _preflight_or_print(parent_menu):
    logger = parent_menu.logger.getChild("my_telegram.local_browser")
    dep_ok, dep_reason = check_local_browser_dependencies(logger=logger)
    if dep_ok:
        return logger
    print("Local browser dependency check failed.")
    if dep_reason and dep_reason.startswith("playwright_not_installed"):
        print(PLAYWRIGHT_INSTALL_HINT)
    elif dep_reason == "playwright_sync_api_loop_conflict":
        print("Local browser session conflict detected. Close the prior browser session and retry.")
    elif dep_reason and "run_playwright_install" in dep_reason:
        print("Playwright browser runtime is missing.")
        print("Run:")
        print("  playwright install")
    else:
        print(f"Dependency error: {dep_reason or 'unknown'}")
    return None


def run_local_browser_mytelegram_login_cli(parent_menu) -> bool:
    """
    Manual local desktop browser login-only flow.
    """
    logger = _preflight_or_print(parent_menu)
    if not logger:
        return False

    backend = parent_menu.device_manager.backends.get("ldplayer")
    instance_name = parent_menu.config.ldplayer.default_instance
    serial = None
    adb = None

    if backend and instance_name:
        serial = parent_menu._get_any_serial(backend) or parent_menu._ensure_ldplayer_serial(backend, instance_name)
        adb = backend.adb

    ok, reason = run_local_browser_login_flow(
        backend=backend,
        instance_name=instance_name,
        adb=adb,
        serial=serial,
        logger=logger,
    )
    if ok:
        print("Local browser my.telegram login completed. Session saved.")
    else:
        print(f"Local browser my.telegram login failed: {reason or 'unknown error'}")
    return ok


def run_local_browser_mytelegram_create_api_cli(parent_menu) -> bool:
    """
    Manual local desktop browser API-create-only flow.
    """
    logger = _preflight_or_print(parent_menu)
    if not logger:
        return False

    backend = parent_menu.device_manager.backends.get("ldplayer")
    instance_name = parent_menu.config.ldplayer.default_instance
    serial = None
    adb = None

    if backend and instance_name:
        serial = parent_menu._get_any_serial(backend) or parent_menu._ensure_ldplayer_serial(backend, instance_name)
        adb = backend.adb

    ok, reason = run_local_browser_create_api_flow(
        backend=backend,
        instance_name=instance_name,
        adb=adb,
        serial=serial,
        logger=logger,
    )
    if ok:
        print("Local browser API creation completed. Credentials saved.")
    else:
        print(f"Local browser API creation failed: {reason or 'unknown error'}")
    return ok


class MyTelegramMenu:
    def __init__(self, parent_menu):
        self.parent = parent_menu

    def show(self):
        while True:
            print("\n=== MyTelegram Tools ===")
            print("1) Local Browser Login")
            print("2) Local Browser Create API")
            print("q) Back")
            choice = input("Select: ").strip().lower()
            if choice == "1":
                self.local_browser_login()
            elif choice == "2":
                self.local_browser_create_api()
            elif choice in {"q", "quit", "back"}:
                return
            else:
                print("Invalid selection.")

    def local_browser_login(self):
        return run_local_browser_mytelegram_login_cli(self.parent)

    def local_browser_create_api(self):
        return run_local_browser_mytelegram_create_api_cli(self.parent)
