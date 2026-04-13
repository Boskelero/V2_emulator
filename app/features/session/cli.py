from __future__ import annotations

from pathlib import Path

from app.features.session.controller import build_session
from app.features.session.pyrogram import build_pyrogram_session
from app.features.session.telethon import build_telethon_session
from app.features.session.tdata import build_tdata
from app.features.session.validator import (
    validate_all_pyrogram_sessions,
    validate_all_telethon_sessions,
    validate_pyrogram_session,
    validate_telethon_session,
)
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
            print("4) Validate Pyrogram session")
            print("5) Validate all Pyrogram sessions")
            print("6) Validate Telethon session")
            print("7) Validate all Telethon sessions")
            print("q) Back")
            choice = input("Select: ").strip().lower()
            if choice == "1":
                self._pyrogram()
            elif choice == "2":
                self._telethon()
            elif choice == "3":
                self._tdata()
            elif choice == "4":
                self._validate_pyrogram()
            elif choice == "5":
                self._validate_all_pyrogram()
            elif choice == "6":
                self._validate_telethon()
            elif choice == "7":
                self._validate_all_telethon()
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
                if (export_dir / "pyrogram" / "session.txt").exists():
                    print("[+] Session file saved: pyrogram/session.txt")
                if (export_dir / "account.json").exists():
                    print("[+] Account snapshot saved: account.json")
                if (export_dir / "meta.txt").exists():
                    print("[+] Meta file saved: meta.txt")
                if (export_dir / "f2a.txt").exists():
                    print("[+] F2A file saved: f2a.txt")
            return

        if reason in {"session_code_not_found", "clipboard_empty"}:
            print("[-] Failed to extract Telegram login code")
            return
        print(f"[-] Pyrogram session build failed: {reason or 'unknown error'}")

    def _telethon(self):
        logger = self.parent.logger.getChild("session.telethon")
        backend = self.parent.device_manager.backends.get("ldplayer")
        if not backend:
            print("[-] Telethon session build failed: ldplayer_backend_unavailable")
            return

        instance_name = getattr(getattr(self.parent, "config", None), "ldplayer", None)
        instance_name = getattr(instance_name, "default_instance", None)
        get_serial = getattr(self.parent, "_get_any_serial", None)
        ensure_serial = getattr(self.parent, "_ensure_ldplayer_serial", None)

        serial = get_serial(backend) if callable(get_serial) else None
        if not serial and callable(ensure_serial) and instance_name:
            serial = ensure_serial(backend, instance_name)
        if not serial:
            print("[-] Telethon session build failed: no_adb_serial")
            return

        ok, session_string, reason = build_telethon_session(
            return_string=True,
            logger=logger,
            adb=backend.adb,
            serial=serial,
            backend=backend,
        )
        if ok and session_string:
            print("[+] Telethon session created and saved.")
            print("[+] JSON updated.")
            current = load_current_account_record() or {}
            phone = current.get("phone_key") or current.get("phone_number") or "unknown"
            print(f"[+] Phone: {phone}")
            if reason == "export_failed":
                print("[!] Export files could not be fully created.")
            else:
                export_dir = Path("sessions") / str(phone)
                print(f"[+] Export folder created: {export_dir.as_posix()}/")
                if (export_dir / "telethon" / "session.txt").exists():
                    print("[+] Session file saved: telethon/session.txt")
                if (export_dir / "account.json").exists():
                    print("[+] Account snapshot saved: account.json")
                if (export_dir / "meta.txt").exists():
                    print("[+] Meta file saved: meta.txt")
                if (export_dir / "f2a.txt").exists():
                    print("[+] F2A file saved: f2a.txt")
            return

        if reason in {"session_code_not_found", "clipboard_empty"}:
            print("[-] Failed to extract Telegram login code")
            return
        print(f"[-] Telethon session build failed: {reason or 'unknown error'}")

    def _tdata(self):
        logger = self.parent.logger.getChild("session.tdata")
        build_tdata(logger=logger)

    def _validate_pyrogram(self):
        logger = self.parent.logger.getChild("session.pyrogram.validate")
        payload, file_written = validate_pyrogram_session(logger=logger)
        status = payload.get("status")
        reason = payload.get("reason")

        if status == "valid":
            print("[+] Pyrogram session is valid.")
            user_id = payload.get("user_id")
            username = payload.get("username")
            if user_id is not None:
                print(f"[+] User ID: {user_id}")
            if username:
                print(f"[+] Username: {username}")
        elif status == "invalid":
            print("[-] Pyrogram session is invalid.")
            print(f"[-] Reason: {reason or 'unauthorized'}")
        else:
            print("[!] Could not fully validate Pyrogram session.")
            print(f"[!] Reason: {reason or 'unknown_error'}")

        if file_written:
            print("[+] Validation file saved: pyrogram_validation.txt")

    def _validate_all_pyrogram(self):
        logger = self.parent.logger.getChild("session.pyrogram.validate_all")

        def _progress(event: str, phone_key: str, status: str | None, reason: str | None):
            if event == "start":
                print(f"[>] Validating {phone_key} ...")
                return
            if status == "valid":
                print(f"[+] {phone_key} valid")
                return
            if status == "invalid":
                print(f"[-] {phone_key} invalid")
                return
            print(f"[!] {phone_key} error: {reason or 'unknown_error'}")

        summary = validate_all_pyrogram_sessions(logger=logger, progress_callback=_progress)
        total = int(summary.get("total") or 0)
        if total == 0:
            print("[-] No Pyrogram sessions found in sessions/.")
            return

        print("[+] Bulk validation complete.")
        print(f"[+] Total: {total}")
        print(f"[+] Valid: {int(summary.get('valid') or 0)}")
        print(f"[-] Invalid: {int(summary.get('invalid') or 0)}")
        print(f"[!] Error: {int(summary.get('error') or 0)}")

    def _validate_telethon(self):
        logger = self.parent.logger.getChild("session.telethon.validate")
        payload, file_written = validate_telethon_session(logger=logger)
        status = payload.get("status")
        reason = payload.get("reason")

        if status == "valid":
            print("[+] Telethon session is valid.")
            user_id = payload.get("user_id")
            username = payload.get("username")
            if user_id is not None:
                print(f"[+] User ID: {user_id}")
            if username:
                print(f"[+] Username: {username}")
        elif status == "invalid":
            print("[-] Telethon session is invalid.")
            print(f"[-] Reason: {reason or 'unauthorized'}")
        else:
            print("[!] Could not fully validate Telethon session.")
            print(f"[!] Reason: {reason or 'unknown_error'}")

        if file_written:
            print("[+] Validation file saved: telethon_validation.txt")

    def _validate_all_telethon(self):
        logger = self.parent.logger.getChild("session.telethon.validate_all")

        def _progress(event: str, phone_key: str, status: str | None, reason: str | None):
            if event == "start":
                print(f"[>] Validating {phone_key} ...")
                return
            if status == "valid":
                print(f"[+] {phone_key} valid")
                return
            if status == "invalid":
                print(f"[-] {phone_key} invalid")
                return
            print(f"[!] {phone_key} error: {reason or 'unknown_error'}")

        summary = validate_all_telethon_sessions(logger=logger, progress_callback=_progress)
        total = int(summary.get("total") or 0)
        if total == 0:
            print("[-] No Telethon sessions found in sessions/.")
            return

        print("[+] Bulk Telethon validation complete.")
        print(f"[+] Total: {total}")
        print(f"[+] Valid: {int(summary.get('valid') or 0)}")
        print(f"[-] Invalid: {int(summary.get('invalid') or 0)}")
        print(f"[!] Error: {int(summary.get('error') or 0)}")

