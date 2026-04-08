from __future__ import annotations

from pathlib import Path

from app.features.proxy.service import ProxyManager
from app.features.sockstun.reset_proxy import reset_proxy_flow
from app.features.sockstun.setup_flow import setup_proxy_with_retry


class ProxyMenu:
    def __init__(self, parent_menu):
        self.parent = parent_menu
        self.proxy_manager: ProxyManager = parent_menu.proxy_manager

    def show(self):
        proxy_path = self.proxy_manager.proxy_list_path
        while True:
            print("\n=== Proxy Manager ===")
            print(f"File: {proxy_path}")
            print("1) Show total proxies")
            print("2) Add proxies (host:port or host:port:user:pass), blank line to finish")
            print("3) Show first 5 proxies")
            print("4) Reset current proxy (remove SocksTun + consume proxy)")
            print("5) Setup proxy (Sockstun + verify IP)")
            print("q) Back")
            choice = input("Select: ").strip().lower()
            if choice == "1":
                total = self.proxy_manager.file_count()
                print(f"Total proxies: {total}")
            elif choice == "2":
                self._add_proxies()
            elif choice == "3":
                self._show_first()
            elif choice == "4":
                self._reset_proxy()
            elif choice == "5":
                self._setup_proxy()
            elif choice in {"q", "quit", "back"}:
                return
            else:
                print("Invalid selection.")

    def _add_proxies(self):
        print("Paste proxies, one per line. Blank line to finish:")
        lines: list[str] = []
        while True:
            line = input().strip()
            if not line:
                break
            lines.append(line)
        added = self.proxy_manager.file_add_proxies(lines)
        print(f"Added {added} new proxies.")

    def _show_first(self):
        first = self.proxy_manager.file_first_lines(5)
        if not first:
            print("No proxies found.")
        else:
            print("First proxies:")
            for ln in first:
                print(f"- {ln}")

    def _reset_proxy(self):
        backend = self.parent.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return
        instance_name = self.parent.config.ldplayer.default_instance
        if not instance_name:
            print("ERROR: No LDPlayer instance configured.")
            return
        serial = self.parent._get_any_serial(backend) or self.parent._ensure_ldplayer_serial(backend, instance_name)
        reset_proxy_flow(
            backend=backend,
            instance_name=instance_name,
            config=self.parent.sockstun_cfg,
            serial=serial,
            logger=self.parent.logger.getChild("proxy.reset"),
        )

    def _setup_proxy(self):
        backend = self.parent.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return
        instance_name = self.parent.config.ldplayer.default_instance
        if not instance_name:
            print("ERROR: No LDPlayer instance configured.")
            return
        serial = self.parent._get_any_serial(backend) or self.parent._ensure_ldplayer_serial(backend, instance_name)

        ok, proxy_line, ip = setup_proxy_with_retry(
            backend=backend,
            instance_name=instance_name,
            config=self.parent.sockstun_cfg,
            serial=serial,
            logger=self.parent.logger.getChild("proxy.setup"),
            max_attempts=3,
        )
        if ok:
            print(f"Proxy setup success. Proxy={proxy_line} IP={ip}")
        else:
            print("Proxy setup failed.")
