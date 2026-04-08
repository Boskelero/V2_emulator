from __future__ import annotations

from pathlib import Path
from typing import Callable, Dict

from app.features.emulator.manager import DeviceManager
from app.features.proxy.service import ProxyManager
from app.features.proxy.cli import ProxyMenu
from app.features.emulator.cli import EmulatorMenu
from app.jobs.service import JobService
from app.workflows.cycle_runner import CycleRunner
from app.workflows.diagnostics import Diagnostics
from app.features.sockstun import (
    is_sockstun_installed,
    load_sockstun_config,
)
from app.features.telegram import (
    check_proxy_ip_allowed,
    ensure_telegram_installed,
    is_telegram_installed,
    load_telegram_config,
)
from app.features.telegram.flow.controller import start_controller
from app.features.my_telegram.cli import MyTelegramMenu
from app.features.telegram.cli import TelegramMenu
from app.features.fivesim.cli import FiveSimMenu
from app.workflows.cli import WorkflowMenu

class MainMenu:
    """Thin terminal menu that delegates to domain services/workflows."""

    def __init__(
        self,
        *,
        device_manager: DeviceManager,
        proxy_manager: ProxyManager,
        job_service: JobService,
        logger,
        config,
        template_name: str,
    ):
        self.device_manager = device_manager
        self.proxy_manager = proxy_manager
        self.job_service = job_service
        self.logger = logger
        self.config = config
        self.template_name = template_name
        self.sockstun_cfg = load_sockstun_config()
        self.sockstun_ready = False
        self.sockstun_ip = None

        self.cycle_runner = CycleRunner(job_service, device_manager, proxy_manager, logger, template_name)
        self.diagnostics = Diagnostics(device_manager, logger)

        self.actions: Dict[str, Callable[[], None]] = {
            "1": self.workflow_tools_menu,
            "3": self.proxy_manager_menu,
            "4": self.emulator_tools_menu,
            "5": self.settings_menu,
            "6": self.run_diagnostics,
            "10": self.telegram_tools_menu,
            "12": self.my_telegram_tools_menu,
            "13": self.fivesim_tools_menu,
            "0": self.exit_app,
            "q": self.exit_app,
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
    def workflow_tools_menu(self):
        WorkflowMenu(self).show()

    def proxy_manager_menu(self):
        ProxyMenu(self).show()

    def emulator_tools_menu(self):
        EmulatorMenu(self).show()

    def telegram_tools_menu(self):
        TelegramMenu(self).show()

    def fivesim_tools_menu(self):
        FiveSimMenu(self).show()

    def my_telegram_tools_menu(self):
        MyTelegramMenu(self).show()

    def settings_menu(self):
        print("Config loaded from", self.config_path_display())
        print("Default LDPlayer instance:", self.config.ldplayer.default_instance)
        print("Template instance (read-only):", self.template_name)
        print("Environment overrides: LOG_LEVEL, LOG_FILE, ADB_PATH, LDPLAYER_CONSOLE, LDPLAYER_TEMPLATE")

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
        backend = self.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return False

        # Clone a fresh runtime from the template and test ADB
        print(f"Cloning runtime from template '{self.template_name}' ...")
        ok, info = backend.hard_reset_instance(
            name=None,
            template_name=self.template_name,
            wait_for_adb=True,
            stop_timeout=10,
        )
        if not ok:
            reason = (info or {}).get("reason") if isinstance(info, dict) else info
            print(f"FAILED: Could not create runtime from template. Reason: {reason or 'unknown'}")
            return False

        runtime_name = info.get("new_instance")
        serial = info.get("serial")

        if serial:
            print(f"SUCCESS: Runtime '{runtime_name}' is running. ADB serial: {serial}")
            return True

        # Fallback: try light launch + adb attach just in case
        print("Runtime created but no ADB serial detected yet; attempting quick ADB attach...")
        running = backend.launch_no_adb(runtime_name, timeout=45)
        backend = self.device_manager.backends.get("ldplayer")
        if not running:
            print("ERROR: Launch failed. Enable ADB local connection in LDPlayer.")
        # Attempt quick ADB connect (non-blocking)
        instances = list(backend.list_instances())
        inst = next((i for i in instances if i.name == runtime_name), None)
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
        except Exception:
            serial = None
        if not serial:
            _print_adb_enable_steps()
            print("No ADB device; will try ldconsole fallback.")

        if running and serial:
            print(f"SUCCESS: Runtime '{runtime_name}' running; ADB connected: {serial}")
            return True
        elif running:
            print("WARNING: Instance running; ADB not reachable.")
            return False
        else:
            print("ERROR: Instance not running.")
            return False

    def test_ldplayer_hard_reset(self):
        backend = self.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return False

        # Auto-pick a running runtime (non-template) to retire; if none, skip stop/remove.
        insts = [
            inst for inst in backend.list_instances()
            if inst.name.lower() != self.template_name.lower() and inst.state == "running"
        ]
        instance_name = insts[0].name if insts else None
        if instance_name:
            print(f"Auto-selected runtime to retire: {instance_name}")
        else:
            print("No running runtime found; will just create a new one.")

        print(f"Hard resetting (clone from template '{self.template_name}') ...")
        ok, info = backend.hard_reset_instance(instance_name, template_name=self.template_name, remove_old=bool(instance_name))
        if ok:
            new_name = info.get("new_instance")
            serial = info.get("serial")
            tpl = info.get("template")
            print(f"SUCCESS: Cloned from '{tpl}' to '{new_name}'. ADB serial: {serial or 'unknown'}")
            if instance_name:
                print(f"Old runtime '{instance_name}' was stopped/removed (best effort).")
            else:
                print("Old runtime not specified; only new runtime created.")
            return True
        reason = (info or {}).get("reason") if isinstance(info, dict) else info
        tpl = info.get("template") if isinstance(info, dict) else None
        print(f"FAILED: Hard reset error -> {reason or 'unknown'} (old: {instance_name}, template: {tpl or 'n/a'})")
        return False

    def install_sockstun(self):
        backend = self.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return False

        instance_name = self.config.ldplayer.default_instance
        if not instance_name:
            print("ERROR: No LDPlayer instance configured.")
            return False

        serial = self._get_any_serial(backend) or self._ensure_ldplayer_serial(backend, instance_name)

        sockstun_logger = self.logger.getChild("sockstun")
        sockstun_cfg = self.sockstun_cfg
        from app.features.sockstun.setup_flow import setup_proxy_with_retry

        ok, proxy_line, ip = setup_proxy_with_retry(
            backend=backend,
            instance_name=instance_name,
            config=sockstun_cfg,
            serial=serial,
            logger=sockstun_logger,
            max_attempts=3,
        )
        self.sockstun_ready = ok and bool(ip)
        if ok and ip:
            self.sockstun_ip = ip
            print(f"Proxy setup success. Device IP: {ip}")
            return True
        print("Proxy setup failed.")
        return False

    def install_telegram(self):
        backend = self.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return False

        instance_name = self.config.ldplayer.default_instance
        if not instance_name:
            print("ERROR: No LDPlayer instance configured.")
            return False

        tg_logger = self.logger.getChild("telegram")
        tg_cfg = load_telegram_config()

        serial = self._require_proxy_ready(backend, instance_name, tg_cfg, tg_logger)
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

        # refresh serial after launch attempts
        serial = getattr(backend, "last_started_serial", None) or self._get_any_serial(backend)
        success, err = start_controller(adb=backend.adb, serial=serial, logger=tg_logger)
        if success:
            print("Telegram ready: SMS code screen detected.")
        else:
            print(f"Telegram failed: {err or 'unknown error'}.")
        return success

    def exit_app(self):
        self.running = False
        print("Bye!")

    # Helpers -------------------------------------------------------------
    def _print_cycle_result(self, result):
        if not result:
            print("No result.")
            return
        print(f"Result: {result.status}")
        print(f"Reason: {result.reason}")
        print(f"Attempts: {result.attempts} | Failures: {result.failures} | Hard reset used: {result.hard_reset_used}")
        if result.runtime_instance:
            print(f"Runtime: {result.runtime_instance}")
        if result.serial:
            print(f"ADB serial: {result.serial}")

    def _get_any_serial(self, backend):
        """Return last known or first visible ADB serial for the backend."""
        serial = getattr(backend, "last_started_serial", None)
        if serial:
            return serial
        port = getattr(backend, "last_started_adb_port", None)
        if port:
            backend._adb_connect_port(port)  # type: ignore[attr-defined]
        try:
            devices = backend.adb.devices()
            return devices[0] if devices else None
        except Exception:
            return None

    def _print_header(self):
        print("\n=== Automation CLI ===")
        print("1) Workflow tools")
        print("3) Proxy manager")
        print("4) LDPlayer tools")
        print("5) Settings")
        print("6) Diagnostics")
        print("10) Telegram tools")
        print("12) MyTelegram tools")
        print("13) 5sim tools")
        print("0/q) Exit")

    def _require_proxy_ready(self, backend, instance_name: str, tg_cfg, tg_logger):
        serial = self._get_any_serial(backend) or self._ensure_ldplayer_serial(backend, instance_name)
        if not serial:
            print("ERROR: No ADB device available. Launch LDPlayer and rerun option 10.")
            return None

        if not is_sockstun_installed(backend=backend, serial=serial, config=self.sockstun_cfg, logger=tg_logger):
            print("Proxy not ready: Sockstun not installed. Run option 10 first.")
            self.sockstun_ready = False
            return None

        allowed, device_ip, host_ip, reason = check_proxy_ip_allowed(
            tg_cfg, tg_logger, adb=backend.adb, serial=serial
        )
        if not allowed:
            print("Blocked: proxy/IP gate not satisfied. Run option 10 to reapply proxy.")
            if reason == "blocked-ip-match-host":
                print("Device IP matches host IP (proxy inactive).")
            elif reason == "blocked-device-ip-missing":
                print("Device IP missing.")
            elif reason == "blocked-host-ip-missing":
                print("Host IP missing.")
            else:
                print("Proxy check failed.")
            tg_logger.error(
                "Telegram blocked by proxy gate: device_ip=%s host_ip=%s reason=%s",
                device_ip,
                host_ip,
                reason,
            )
            self.sockstun_ready = False
            return None

        self.sockstun_ready = True
        self.sockstun_ip = device_ip
        if device_ip:
            print(f"Proxy ready. Device IP: {device_ip}")
        return serial

    def _ensure_ldplayer_serial(self, backend, instance_name: str):
        """
        Try to start the instance and attach ADB so option 10 can set proxy.
        Mirrors the lightweight flow from test_ldplayer but without prompts.
        """
        serial = self._get_any_serial(backend)
        if serial:
            return serial

        try:
            backend.launch_no_adb(instance_name, timeout=45)
        except Exception:
            pass

        instances = list(backend.list_instances())
        inst = next((i for i in instances if i.name == instance_name), None)
        port = getattr(inst, "adb_port", None)

        if port:
            try:
                before = set()
                try:
                    before = set(backend.adb.devices())
                except Exception:
                    before = set()
                serial = backend.wait_for_adb_port(before, port, timeout=90, interval=5)
                if serial:
                    backend.last_started_serial = serial
                    backend.last_started_adb_port = port
                    return serial
                backend._adb_connect_port(port)  # type: ignore[attr-defined]
                serials = backend.adb.devices()
                if serials:
                    backend.last_started_serial = serials[0]
                    backend.last_started_adb_port = port
                    return serials[0]
            except Exception:
                pass

        try:
            serials = backend.adb.devices()
            if serials:
                backend.last_started_serial = serials[0]
                backend.last_started_adb_port = port
                return serials[0]
        except Exception:
            return None
        return None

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
