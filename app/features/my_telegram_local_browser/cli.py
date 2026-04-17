from __future__ import annotations

from app.features.my_telegram_local_browser.controller import (
    run_fetch_telegram_web_login_code_flow,
    run_local_browser_create_api_flow,
    run_local_browser_login_flow,
    run_local_browser_mytelegram_flow,
    run_proxied_browser_proxy_diagnostic,
    run_proxied_mytelegram_debug_flow,
    run_proxied_mytelegram_full_flow,
)
from app.features.my_telegram_local_browser.browser_launcher import (
    PLAYWRIGHT_INSTALL_HINT,
    check_local_browser_dependencies,
)

APP_CREATION_SUBMIT_REASONS = {
    "app_title_field_missing",
    "app_short_name_field_missing",
    "app_url_field_missing",
    "app_description_field_missing",
    "app_creation_field_value_not_applied",
    "duplicate_short_name",
    "invalid_short_name",
    "create_application_button_missing",
    "app_creation_submit_no_navigation",
    "app_creation_submit_same_form_no_validation",
    "app_creation_submit_button_disabled",
    "app_creation_submit_platform_not_applied",
    "app_creation_form_stuck",
    "api_create_failed",
    "api_credentials_not_found",
}


def _is_app_creation_submit_reason(reason: str | None) -> bool:
    token = str(reason or "").strip().lower()
    if not token:
        return False
    if token.startswith("app_creation_"):
        return True
    return token in APP_CREATION_SUBMIT_REASONS


def _preflight_or_print(parent_menu, *, logger_name: str = "my_telegram.local_browser"):
    logger = parent_menu.logger.getChild(logger_name)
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
        print("Local browser my.telegram login completed. Browser session saved.")
        print("Next step: run 'Local Browser Create API Only' to save API ID and API hash.")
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


def run_local_browser_mytelegram_full_flow_cli(parent_menu) -> bool:
    """
    Manual local desktop browser full MyTelegram flow:
    login + create API credentials.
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

    ok, reason = run_local_browser_mytelegram_flow(
        backend=backend,
        instance_name=instance_name,
        adb=adb,
        serial=serial,
        logger=logger,
    )
    if ok:
        print("Local browser MyTelegram full flow completed. Credentials saved.")
    else:
        print(f"Local browser MyTelegram full flow failed: {reason or 'unknown error'}")
    return ok


def run_fetch_telegram_web_login_code_cli(parent_menu) -> bool:
    """
    Fetch already-sent Telegram web login code only.
    Does not open my.telegram.org or request a new code.
    """
    logger = parent_menu.logger.getChild("my_telegram.code_fetch")

    backend = parent_menu.device_manager.backends.get("ldplayer")
    instance_name = parent_menu.config.ldplayer.default_instance
    serial = None
    adb = None

    if backend and instance_name:
        serial = parent_menu._get_any_serial(backend) or parent_menu._ensure_ldplayer_serial(backend, instance_name)
        adb = backend.adb

    ok, reason, code = run_fetch_telegram_web_login_code_flow(
        backend=backend,
        instance_name=instance_name,
        adb=adb,
        serial=serial,
        logger=logger,
    )
    if ok:
        print(f"Telegram web login code fetched: {code}")
    else:
        print(f"Telegram web login code fetch failed: {reason or 'unknown error'}")
    return ok


def run_proxied_headless_mytelegram_full_flow_cli(parent_menu) -> bool:
    """
    Proxied headless full MyTelegram flow.
    """
    logger = _preflight_or_print(parent_menu, logger_name="my_telegram.proxied_browser")
    if not logger:
        return False

    backend = parent_menu.device_manager.backends.get("ldplayer")
    instance_name = parent_menu.config.ldplayer.default_instance
    serial = None
    adb = None

    if backend and instance_name:
        serial = parent_menu._get_any_serial(backend) or parent_menu._ensure_ldplayer_serial(backend, instance_name)
        adb = backend.adb

    ok, reason = run_proxied_mytelegram_full_flow(
        backend=backend,
        instance_name=instance_name,
        adb=adb,
        serial=serial,
        logger=logger,
        headless=True,
    )
    if ok:
        print("Proxied headless MyTelegram full flow completed. Credentials saved.")
    else:
        print(f"Proxied headless MyTelegram full flow failed: {reason or 'unknown error'}")
        if reason == "http_proxy_list_empty":
            print("HTTP proxy list is empty or missing. Add proxies to app/features/proxy/http-proxy-list.txt and retry.")
        if _is_app_creation_submit_reason(reason):
            print("MyTelegram login succeeded but app creation failed. Retry with option 6 Proxied Browser Debug Flow or option 2 Local Browser Create API Only.")
    return ok


def run_proxied_browser_debug_mytelegram_full_flow_cli(parent_menu) -> bool:
    """
    Proxied browser debug full MyTelegram flow.
    """
    logger = _preflight_or_print(parent_menu, logger_name="my_telegram.proxied_browser")
    if not logger:
        return False

    backend = parent_menu.device_manager.backends.get("ldplayer")
    instance_name = parent_menu.config.ldplayer.default_instance
    serial = None
    adb = None

    if backend and instance_name:
        serial = parent_menu._get_any_serial(backend) or parent_menu._ensure_ldplayer_serial(backend, instance_name)
        adb = backend.adb

    ok, reason = run_proxied_mytelegram_debug_flow(
        backend=backend,
        instance_name=instance_name,
        adb=adb,
        serial=serial,
        logger=logger,
    )
    if ok:
        print("Proxied browser debug MyTelegram full flow completed. Credentials saved.")
    else:
        print(f"Proxied browser debug MyTelegram full flow failed: {reason or 'unknown error'}")
        if reason == "http_proxy_list_empty":
            print("HTTP proxy list is empty or missing. Add proxies to app/features/proxy/http-proxy-list.txt and retry.")
    return ok


def run_proxied_browser_proxy_check_cli(parent_menu) -> bool:
    """
    Standalone proxied browser proxy diagnostic for HTTP proxy list.
    """
    logger = _preflight_or_print(parent_menu, logger_name="my_telegram.proxied_browser")
    if not logger:
        return False

    ok, reason, summary = run_proxied_browser_proxy_diagnostic(
        logger=logger,
        headless=False,
    )

    proxy_server = str(summary.get("proxy_server") or "unknown")
    print(f"Proxy server: {proxy_server}")
    print("HTTP proxy used: yes")

    results = summary.get("results") or []
    for item in results:
        url = str(item.get("url") or "")
        if bool(item.get("ok")):
            preview = str(item.get("preview") or "")
            print(f"OK   {url} | preview={preview}")
        else:
            error = str(item.get("error") or "unknown")
            print(f"FAIL {url} | error={error}")

    succeeded = summary.get("succeeded_urls") or []
    failed = summary.get("failed_urls") or []
    print(f"Succeeded URLs: {len(succeeded)}")
    print(f"Failed URLs: {len(failed)}")
    print(f"Recommendation: {summary.get('recommendation') or 'No recommendation.'}")

    if not ok:
        print(f"Proxy diagnostic failed: {reason or 'unknown error'}")
        if reason == "http_proxy_list_empty":
            print("HTTP proxy list is empty or missing. Add proxies to app/features/proxy/http-proxy-list.txt and retry.")
    return ok


class MyTelegramMenu:
    def __init__(self, parent_menu):
        self.parent = parent_menu

    def show(self):
        while True:
            print("\n=== MyTelegram Tools ===")
            print("1) Local Browser Login Only")
            print("2) Local Browser Create API Only")
            print("3) Local Browser MyTelegram Full Flow")
            print("4) Recovery: Fetch MyTelegram Code Only")
            print("5) Proxied Headless Full Flow")
            print("6) Proxied Browser Debug Flow")
            print("7) Proxied Browser Proxy Check")
            print("q) Back")
            choice = input("Select: ").strip().lower()
            if choice == "1":
                self.local_browser_login()
            elif choice == "2":
                self.local_browser_create_api()
            elif choice == "3":
                self.local_browser_mytelegram_full_flow()
            elif choice == "4":
                self.fetch_telegram_web_login_code_only()
            elif choice == "5":
                self.proxied_headless_full_flow()
            elif choice == "6":
                self.proxied_browser_debug_flow()
            elif choice == "7":
                self.proxied_browser_proxy_check()
            elif choice in {"q", "quit", "back"}:
                return
            else:
                print("Invalid selection.")

    def local_browser_login(self):
        return run_local_browser_mytelegram_login_cli(self.parent)

    def local_browser_create_api(self):
        return run_local_browser_mytelegram_create_api_cli(self.parent)

    def local_browser_mytelegram_full_flow(self):
        return run_local_browser_mytelegram_full_flow_cli(self.parent)

    def fetch_telegram_web_login_code_only(self):
        return run_fetch_telegram_web_login_code_cli(self.parent)

    def proxied_headless_full_flow(self):
        return run_proxied_headless_mytelegram_full_flow_cli(self.parent)

    def proxied_browser_debug_flow(self):
        return run_proxied_browser_debug_mytelegram_full_flow_cli(self.parent)

    def proxied_browser_proxy_check(self):
        return run_proxied_browser_proxy_check_cli(self.parent)
