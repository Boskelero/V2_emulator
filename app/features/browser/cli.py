from __future__ import annotations

from app.features.browser.config import load_browser_config
from app.features.browser.controller import (
    browser_setup_controller,
    browser_search_controller,
    browser_visit_controller,
    browser_close_tabs_controller,
    browser_warmup_controller,
)


class BrowserMenu:
    """Simple CLI placeholder for future browser automation."""

    def __init__(self, parent_menu):
        self.parent = parent_menu
        base_logger = getattr(parent_menu, "logger", None)
        self.logger = base_logger.getChild("browser") if base_logger else None
        self.config = load_browser_config()

    def show(self):
        while True:
            print("\n=== Browser Tools ===")
            print("1) Config & first time enter browser")
            print("2) Google search")
            print("3) Visit website")
            print("4) Delete all tabs")
            print("5) Browser warmup")
            print("q) Back")
            choice = input("Select: ").strip().lower()
            if choice == "1":
                adb, serial, emulator_name = self._get_adb_and_serial()
                if serial and adb:
                    browser_setup_controller(
                        adb=adb,
                        serial=serial,
                        logger=self.logger,
                        config=self.config,
                        emulator_name=emulator_name,
                    )
            elif choice == "2":
                adb, serial, _ = self._get_adb_and_serial()
                query = input("Search query [random from file if empty]: ").strip()
                if serial and adb:
                    browser_search_controller(query, adb=adb, serial=serial, logger=self.logger, config=self.config)
            elif choice == "3":
                adb, serial, _ = self._get_adb_and_serial()
                url = input("Website URL [random curated if empty]: ").strip()
                if serial and adb:
                    browser_visit_controller(url, adb=adb, serial=serial, logger=self.logger, config=self.config)
            elif choice == "4":
                adb, serial, _ = self._get_adb_and_serial()
                if serial and adb:
                    browser_close_tabs_controller(adb=adb, serial=serial, logger=self.logger, config=self.config)
            elif choice == "5":
                adb, serial, emulator_name = self._get_adb_and_serial()
                if serial and adb:
                    browser_warmup_controller(
                        adb=adb,
                        serial=serial,
                        logger=self.logger,
                        config=self.config,
                        emulator_name=emulator_name,
                    )
            elif choice in {"q", "quit", "back"}:
                return
            else:
                print("Invalid selection.")

    # Helpers -------------------------------------------------------------
    def _get_adb_and_serial(self):
        backend = self.parent.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return None, None, None
        emulator_name = self.parent.config.ldplayer.default_instance
        serial = self.parent._get_any_serial(backend) or self.parent._ensure_ldplayer_serial(
            backend, emulator_name
        )
        if not serial:
            print("No ADB device available. Launch LDPlayer and retry.")
        return getattr(backend, "adb", None), serial, emulator_name
