from __future__ import annotations

from pathlib import Path

from app.features.session.controller import build_session
from app.features.session.pyrogram import build_pyrogram_session
from app.features.session.telethon import build_telethon_session
from app.features.session.tdata import build_tdata
from app.features.fivesim.storage import load_current_account_record


class SessionMenu:
    def __init__(self, parent_menu):
        self.parent = parent_menu

    def show(self):
        while True:
            print("\n=== Session Tools ===")
            print("1) Build Pyrogram session")
            print("2) Build Telethon session")
            print("3) Build TData")
            print("q) Back")
            choice = input("Select: ").strip().lower()
            if choice == "1":
                self._pyrogram()
            elif choice == "2":
                self._telethon()
            elif choice == "3":
                self._tdata()
            elif choice in {"q", "quit", "back"}:
                return
            else:
                print("Invalid selection.")

    def _pyrogram(self):
        logger = self.parent.logger.getChild("session.pyrogram")
        backend = self.parent.device_manager.backends.get("ldplayer")
        if not backend:
            print("[-] Pyrogram session build failed: ldplayer_backend_unavailable")
            return

        instance_name = getattr(getattr(self.parent, "config", None), "ldplayer", None)
        instance_name = getattr(instance_name, "default_instance", None)
        get_serial = getattr(self.parent, "_get_any_serial", None)
        ensure_serial = getattr(self.parent, "_ensure_ldplayer_serial", None)

        serial = get_serial(backend) if callable(get_serial) else None
        if not serial and callable(ensure_serial) and instance_name:
            serial = ensure_serial(backend, instance_name)
        if not serial:
            print("[-] Pyrogram session build failed: no_adb_serial")
            return

        ok, session_string, reason = build_pyrogram_session(
            return_string=True,
            logger=logger,
            adb=backend.adb,
            serial=serial,
            backend=backend,
        )
        if ok and session_string:
            print("[+] Pyrogram session created and saved.")
            print("[+] JSON updated.")
            current = load_current_account_record() or {}
            phone = current.get("phone_key") or current.get("phone_number") or "unknown"
            print(f"[+] Phone: {phone}")
            if reason == "export_failed":
                print("[!] Export files could not be fully created.")
            else:
                export_dir = Path("sessions") / str(phone)
                print(f"[+] Export folder created: {export_dir.as_posix()}/")
                if (export_dir / "pyrogram_session.txt").exists():
                    print("[+] Session file saved: pyrogram_session.txt")
                if (export_dir / "account.json").exists():
                    print("[+] Account snapshot saved: account.json")
                if (export_dir / "f2a.txt").exists():
                    print("[+] F2A file saved: f2a.txt")
            return

        if reason in {"session_code_not_found", "clipboard_empty"}:
            print("[-] Failed to extract Telegram login code")
            return
        print(f"[-] Pyrogram session build failed: {reason or 'unknown error'}")

    def _telethon(self):
        logger = self.parent.logger.getChild("session.telethon")
        build_telethon_session(logger=logger)

    def _tdata(self):
        logger = self.parent.logger.getChild("session.tdata")
        build_tdata(logger=logger)

