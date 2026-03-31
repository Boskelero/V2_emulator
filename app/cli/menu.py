from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Callable, Dict

from app.accounts.service import AccountManager
from app.features.emulator.manager import DeviceManager
from app.features.proxy.service import ProxyManager
from app.jobs.service import JobService
from app.workflows.cycle_runner import CycleRunner
from app.workflows.diagnostics import Diagnostics
from app.core.env import upsert_env
from app.features.postern.config import run_poster_workflow
from app.features.sockstun import ensure_sockstun_installed, is_sockstun_installed
from app.features.sockstun.set_proxy import set_proxy as set_sockstun_proxy
from app.features.sockstun.verify_ip import verify_ip

class MainMenu:
    """Thin terminal menu that delegates to domain services/workflows."""

    def __init__(
        self,
        *,
        device_manager: DeviceManager,
        proxy_manager: ProxyManager,
        account_manager: AccountManager,
        job_service: JobService,
        logger,
        config,
    ):
        self.device_manager = device_manager
        self.proxy_manager = proxy_manager
        self.account_manager = account_manager
        self.job_service = job_service
        self.logger = logger
        self.config = config

        self.cycle_runner = CycleRunner(job_service, device_manager, proxy_manager, logger)
        self.diagnostics = Diagnostics(device_manager, logger)

        self.actions: Dict[str, Callable[[], None]] = {
            "1": self.new_job,
            "2": self.run_cycle,
            "3": self.proxy_manager_menu,
            "4": self.emulator_manager_menu,
            "5": self.account_manager_menu,
            "6": self.show_logs,
            "7": self.settings_menu,
            "8": self.run_diagnostics,
            "9": self.exit_app,
            "10": self.test_ldplayer,
            "11": self.start_postern,
            "12": self.install_sockstun,
        }
        self.running = True

    def run(self) -> None:
        while self.running:
            self._print_header()
            choice = input("Select option: ").strip()
            handler = self.actions.get(choice)
            if handler:
                try:
                    handler()
                except Exception as exc:  # pragma: no cover - CLI fallback
                    self.logger.exception("Action failed: %s", exc)
                    print(f"Error: {exc}")
            else:
                print("Invalid selection.")

    # Action handlers -----------------------------------------------------
    def new_job(self):
        name = input("Job name (blank for 'unnamed'): ").strip() or "unnamed"
        job = self.job_service.create_job(name)
        print(f"Created job {job.id} ({job.name}) status={job.status}")

    def run_cycle(self):
        result = self.cycle_runner.run_once()
        print(f"Cycle result: {result}")

    def proxy_manager_menu(self):
        print("Proxy manager is not implemented yet. TODO: import/list/assign proxies.")

    def emulator_manager_menu(self):
        backends = self.device_manager.list_backends()
        if not backends:
            print("No device backends registered.")
            return
        print(f"Available backends: {', '.join(backends)}")
        target = input(f"Select backend [{backends[0]}]: ").strip() or backends[0]
        instances = self.device_manager.list_instances(target)
        if instances:
            print(f"{target} instances:")
            for inst in instances:
                print(f"- {inst.name} ({inst.state})")
        else:
            print(f"No instances found for backend '{target}'.")
        action = input("Start (s) / Stop (x) an instance? [Enter to skip]: ").strip().lower()
        if action in {"s", "x"}:
            name = input("Instance name: ").strip()
            if not name:
                print("No instance name provided.")
                return
            if action == "s":
                ok = self.device_manager.start_instance(target, name)
                print("Start result:", "ok" if ok else "failed")
            else:
                ok = self.device_manager.stop_instance(target, name)
                print("Stop result:", "ok" if ok else "failed")

    def account_manager_menu(self):
        print("Account manager is not implemented yet. TODO: CRUD, assignment, status.")

    def show_logs(self):
        path = self.config.logging.file_path
        print(f"Logs at {path} (console shows warnings/errors).")

    def settings_menu(self):
        from pathlib import Path

        print("Config loaded from", self.config_path_display())
        print("Default LDPlayer instance:", self.config.ldplayer.default_instance)
        print("Environment overrides: LOG_LEVEL, LOG_FILE, ADB_PATH, LDPLAYER_CONSOLE, LDPLAYER_INSTANCE")

        console_cfg = Path(self.config.ldplayer.console_path)
        default_paths = [Path(r"C:\LDPlayer\ldconsole.exe"), Path(r"C:\Program Files\LDPlayer\ldconsole.exe")]
        resolved_console = next((p for p in [console_cfg, *default_paths] if p.exists()), None)
        if resolved_console:
            print(f"LDPlayer console detected at: {resolved_console}")
        else:
            print("LDPlayer console not found. Set LDPLAYER_CONSOLE or install LDPlayer.")

        adb_cfg = Path(self.config.adb.executable)
        adb_resolved = "system PATH" if adb_cfg.name == "adb" and not adb_cfg.exists() else adb_cfg
        print(f"ADB configured: {adb_resolved}")
        print("If adb not found, set ADB_PATH to adb.exe and rerun.")

    def run_diagnostics(self):
        report = self.diagnostics.run()
        print(report)

    def test_ldplayer(self):
        default = self.config.ldplayer.default_instance or ""
        name = input(f"Instance to test [{default or 'enter name'}]: ").strip() or default
        if not name:
            print("No instance specified.")
            return
        print("Launching instance (adb-skip mode)...")
        backend = self.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return
        running = backend.launch_no_adb(name, timeout=45)
        if not running:
            print("ERROR: Launch failed. Enable ADB local connection in LDPlayer.")
        # Attempt quick ADB connect (non-blocking)
        instances = list(backend.list_instances())
        inst = next((i for i in instances if i.name == name), None)
        is_running_state = inst is not None and inst.state == "running"
        running = running or is_running_state
        serial = None
        try:
            before = set()
            try:
                before = set(backend.adb.devices())
            except Exception:
                before = set()
            if inst and inst.adb_port:
                # Wait for the port to start listening before giving up.
                serial = backend.wait_for_adb_port(before, inst.adb_port, timeout=90, interval=5)
                if serial:
                    backend.last_started_serial = serial
                    backend.last_started_adb_port = inst.adb_port
            if not serial and inst and inst.adb_port:
                backend._adb_connect_port(inst.adb_port)  # type: ignore[attr-defined]
            if not serial:
                serials = backend.adb.devices()
                serial = serials[0] if serials else None
            if serial:
                backend.last_started_serial = serial
                backend.last_started_adb_port = inst.adb_port if inst else None
                print(f"ADB connected: {serial}")
                upsert_env({"FIRST_RUN_DONE": "true"})
        except Exception:
            serial = None
        if not serial:
            _print_adb_enable_steps()
            print("No ADB device; will try ldconsole fallback.")

        installed = self._ensure_postern_installed(name, backend, running, serial_override=serial)

        if installed and running:
            self._launch_postern(name, backend)
            print("SUCCESS: Instance running; Postern opened.")
        elif running:
            print("WARNING: Instance running; Postern not verified.")
        else:
            print("ERROR: Instance not running; Postern skipped.")

    def start_postern(self):
        backend = self.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return

        # Prefer default instance; do not auto-launch here.
        instance_name = self.config.ldplayer.default_instance
        if not instance_name:
            print("ERROR: No LDPlayer instance configured.")
            return

        # Get any reachable device (uses last_started_serial if present)
        serial = getattr(backend, "last_started_serial", None)
        if not serial:
            try:
                devices = backend.adb.devices()
                serial = devices[0] if devices else None
            except Exception:
                serial = None
        if not serial:
            print("ERROR: No ADB device available for Postern setup.")
            return

        print("Postern setup is starting.")
        pkg = os.getenv("POSTERN_PACKAGE", "com.tunnelworkshop.postern")
        apk_path = Path(os.getenv("POSTERN_APK", "config/postern.apk"))
        if not apk_path.exists():
            print(f"ERROR: Postern APK missing at {apk_path}")
            return

        # Quick check/install via adb only (no ldconsole fallbacks here)
        out = backend.adb.shell(f"pm path {pkg}", device=serial).strip()
        if not out or "package:" not in out:
            print("Postern not found; installing via adb...")
            result = subprocess.run(
                [str(backend.adb.adb_path), "-s", serial, "install", "-r", str(apk_path)],
                capture_output=True,
                text=True,
            )
            if result.returncode != 0:
                msg = result.stderr.strip() or result.stdout.strip() or f"rc={result.returncode}"
                print(f"ERROR: Postern install failed: {msg}")
                return
            print("Postern installed.")
        else:
            print("Postern already installed.")

        # Verify after install
        verify = backend.adb.shell(f"pm path {pkg}", device=serial).strip()
        if not verify or "package:" not in verify:
            print("ERROR: Postern verification failed after install.")
            return
        # Launch + post-install workflow
        self._launch_postern(instance_name, backend)
        run_poster_workflow(serial=serial, adb=backend.adb, logger=self.logger.getChild("postern"))
        print("SUCCESS: Postern ready.")

    def install_sockstun(self):
        backend = self.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return

        instance_name = self.config.ldplayer.default_instance
        if not instance_name:
            print("ERROR: No LDPlayer instance configured.")
            return

        serial = getattr(backend, "last_started_serial", None)
        if not serial:
            try:
                devices = backend.adb.devices()
                serial = devices[0] if devices else None
            except Exception:
                serial = None

        sockstun_logger = self.logger.getChild("sockstun")
        already_installed = is_sockstun_installed(
            backend=backend,
            serial=serial,
            logger=sockstun_logger,
        )

        ok = ensure_sockstun_installed(
            backend=backend,
            instance_name=instance_name,
            serial=serial,
            logger=sockstun_logger,
        )
        if not ok:
            print("ERROR: Sockstun install failed.")
            return

        # refresh serial after potential install / device change
        serial = getattr(backend, "last_started_serial", serial)
        if not serial:
            try:
                devices = backend.adb.devices()
                serial = devices[0] if devices else None
            except Exception:
                serial = None

        self._launch_sockstun(instance_name, backend)

        if serial and is_sockstun_installed(backend=backend, serial=serial, logger=sockstun_logger):
            try:
                ok_proxy, proxy_line = set_sockstun_proxy(serial=serial, adb=backend.adb, logger=sockstun_logger)
            except Exception as exc:
                print(f"ERROR: Failed to set Sockstun proxy: {exc}")
                return
            if ok_proxy:
                proxy_label = proxy_line or "unknown proxy"
                if already_installed:
                    print(f"SUCCESS: Sockstun already installed; proxy set to {proxy_label}.")
                else:
                    print(f"SUCCESS: Sockstun installed and opened; proxy set to {proxy_label}.")
                ip = verify_ip(adb=backend.adb, serial=serial)
                if not ip:
                    print("WARNING: IP check failed on device (no host fallback).")
            else:
                print("WARNING: Sockstun opened but proxy could not be set.")
        else:
            print("WARNING: Sockstun installed, but no ADB serial to set/verify proxy.")

    def exit_app(self):
        self.running = False
        print("Bye!")

    # Helpers -------------------------------------------------------------
    def _print_header(self):
        print("\n=== Automation CLI ===")
        print("1) New job")
        print("2) Run cycle")
        print("3) Proxy manager")
        print("4) Emulator manager")
        print("5) Account manager")
        print("6) Logs and reports")
        print("7) Settings")
        print("8) Diagnostics")
        print("9) Exit")
        print("10) Test LDPlayer (start/stop instance)")
        print("11) Start Postern")
        print("12) Install Sockstun")

    # Postern helper -----------------------------------------------------
    def _ensure_postern_installed(self, instance_name, backend, instance_running: bool, serial_override=None):
        pkg = os.getenv("POSTERN_PACKAGE", "com.tunnelworkshop.postern")
        apk_path = Path(os.getenv("POSTERN_APK", "config/postern.apk"))
        if not apk_path.exists():
            print(f"ERROR: Postern APK missing at {apk_path}")
            return

        serial = serial_override or getattr(backend, "last_started_serial", None)
        if not serial:
            # try connecting using recorded adb_port if available
            port = getattr(backend, "last_started_adb_port", None)
            if port:
                backend._adb_connect_port(port)  # type: ignore[attr-defined]
            # fallback: pick first visible device
            try:
                serials = backend.adb.devices()
                serial = serials[0] if serials else None
            except Exception:
                serial = None
        if not serial:
            print("No ADB device; trying ldconsole installapp...")
            if self._verify_postern_console(instance_name, backend, pkg):
                return True
            ok = self._install_postern_via_console(instance_name, backend, apk_path, instance_running)
            verified = self._verify_postern_console(instance_name, backend, pkg)
            return ok and verified

        print(f"Using ADB device: {serial}")
        try:
            out = backend.adb.shell(f"pm path {pkg}", device=serial).strip()
        except Exception as exc:
            self.logger.error("ADB shell failed: %s", exc)
            print(f"ERROR: ADB shell failed: {exc}")
            out = ""

        if out and "package:" in out:
            print("Postern present.")
            return True

        print(f"Installing Postern from {apk_path} ...")
        result = subprocess.run(
            [str(backend.adb.adb_path), "-s", serial, "install", "-r", str(apk_path)],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            print("Postern installed.")
        else:
            msg = result.stderr.strip() or result.stdout.strip() or f"Exit code {result.returncode}"
            print(f"ERROR: Postern install failed: {msg}")
            # Try ldconsole installapp as fallback if instance is running (or even if adb missing)
            self._install_postern_via_console(instance_name, backend, apk_path, instance_running)
            return False
        # Verify install via adb if available
        return self._verify_postern_adb(pkg, backend, serial)

    def _install_postern_via_console(self, instance_name, backend, apk_path: Path, instance_running: bool):
        if not apk_path.exists():
            return False
        print("Trying ldconsole installapp...")
        ok, msg = backend.install_app_via_console(instance_name, apk_path)
        print("ldconsole installapp:", "ok" if ok else f"failed ({msg})")
        return ok

    def _verify_postern_adb(self, pkg: str, backend, serial: str):
        try:
            out = backend.adb.shell(f"pm path {pkg}", device=serial).strip()
            if out and "package:" in out:
                print("Postern verify via adb: ok")
                return True
            else:
                print("ERROR: Postern verify via adb failed.")
                return False
        except Exception as exc:
            self.logger.error("ADB verification failed: %s", exc)
            print(f"ERROR: ADB verification failed: {exc}")
            return False

    def _verify_postern_console(self, instance_name: str, backend, pkg: str):
        print("ldconsole runapp verify...")
        ok, msg = backend.run_app_via_console(instance_name, pkg)
        if ok:
            print("Postern verify via ldconsole: ok")
            return True
        else:
            print(f"ERROR: Postern verify via ldconsole failed: {msg}")
            return False

    def _launch_postern(self, instance_name: str, backend):
        pkg = os.getenv("POSTERN_PACKAGE", "com.tunnelworkshop.postern")
        serial = getattr(backend, "last_started_serial", None)
        if not serial:
            port = getattr(backend, "last_started_adb_port", None)
            if port:
                backend._adb_connect_port(port)  # type: ignore[attr-defined]
            try:
                serials = backend.adb.devices()
                serial = serials[0] if serials else None
            except Exception:
                serial = None
        if serial:
            print("Launch Postern via adb monkey...")
            try:
                out = backend.adb.shell(
                    f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1", device=serial
                ).strip()
                return
            except Exception as exc:
                print(f"ERROR: ADB launch failed: {exc}")

        print("Launch Postern via ldconsole runapp...")
        ok, msg = backend.run_app_via_console(instance_name, pkg)
        print("ldconsole runapp:", "ok" if ok else f"failed ({msg})")

    def _launch_sockstun(self, instance_name: str, backend):
        pkg = os.getenv("SOCKSTUN_PACKAGE", "hev.sockstun")
        serial = getattr(backend, "last_started_serial", None)
        if not serial:
            port = getattr(backend, "last_started_adb_port", None)
            if port:
                backend._adb_connect_port(port)  # type: ignore[attr-defined]
            try:
                serials = backend.adb.devices()
                serial = serials[0] if serials else None
            except Exception:
                serial = None

        if serial:
            print("Launch Sockstun via adb monkey...")
            try:
                backend.adb.shell(
                    f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1", device=serial
                )
                return
            except Exception as exc:
                print(f"ERROR: ADB launch failed: {exc}")

        print("Launch Sockstun via ldconsole runapp...")
        ok, msg = backend.run_app_via_console(instance_name, pkg)
        print("ldconsole runapp:", "ok" if ok else f"failed ({msg})")

    def config_path_display(self) -> str:
        return str(getattr(self.config, "source_path", "config/settings.toml"))


# Local helper for clear ADB instructions
def _print_adb_enable_steps():
    print("\nEnable ADB in LDPlayer (once per instance):")
    print(" 1) In the LDPlayer window, open Settings -> Other settings.")
    print(" 2) Set ADB debugging to 'Open local connection'.")
    print(" 3) Enable Root permission.")
    print(" 4) Save settings, then close/restart the emulator.")
    print(" 5) Rerun option 10 in this menu.")
