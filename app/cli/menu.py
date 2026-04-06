from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Callable, Dict

from app.features.emulator.manager import DeviceManager
from app.features.proxy.service import ProxyManager
from app.jobs.service import JobService
from app.workflows.cycle_runner import CycleRunner
from app.workflows.diagnostics import Diagnostics
from app.core.env import upsert_env
from app.features.postern.config import run_poster_workflow
from app.features.sockstun import (
    ensure_sockstun_installed,
    is_sockstun_installed,
    load_sockstun_config,
)
from app.features.sockstun.set_proxy import set_proxy as set_sockstun_proxy
from app.features.sockstun.verify_ip import verify_ip
from app.features.telegram import (
    check_proxy_ip_allowed,
    ensure_telegram_installed,
    is_telegram_installed,
    launch_telegram,
    load_telegram_config,
)
from app.features.telegram.flow.start import enter_telegram
from app.features.telegram.flow.controller import start_controller
from app.features.fivesim import (
    FiveSimService,
    load_fivesim_config,
    create_account_record,
    list_orders,
    load_current_account_record,
    update_order_status,
    upsert_order,
    update_account_record,
    get_current_account,
)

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
    ):
        self.device_manager = device_manager
        self.proxy_manager = proxy_manager
        self.job_service = job_service
        self.logger = logger
        self.config = config
        self.sockstun_cfg = load_sockstun_config()

        self.cycle_runner = CycleRunner(job_service, device_manager, proxy_manager, logger)
        self.diagnostics = Diagnostics(device_manager, logger)

        self.actions: Dict[str, Callable[[], None]] = {
            "1": self.new_job,
            "2": self.run_cycle,
            "3": self.proxy_manager_menu,
            "4": self.emulator_manager_menu,
            "5": self.settings_menu,
            "6": self.run_diagnostics,
            "7": self.exit_app,
            "8": self.test_ldplayer,
            "9": self.start_postern,
            "10": self.install_sockstun,
            "11": self.install_telegram,
            "12": self.activate_fivesim,
            "13": self.config_my_telegram,
            "14": self.create_telegram_session,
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

    def settings_menu(self):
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

        if running and serial:
            print(f"SUCCESS: Instance running; ADB connected: {serial}")
        elif running:
            print("WARNING: Instance running; ADB not reachable.")
        else:
            print("ERROR: Instance not running.")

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
        serial = self._get_any_serial(backend)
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

        serial = self._get_any_serial(backend) or self._ensure_ldplayer_serial(backend, instance_name)

        sockstun_logger = self.logger.getChild("sockstun")
        sockstun_cfg = self.sockstun_cfg
        already_installed = is_sockstun_installed(
            backend=backend,
            serial=serial,
            config=sockstun_cfg,
            logger=sockstun_logger,
        )

        ok = ensure_sockstun_installed(
            backend=backend,
            instance_name=instance_name,
            config=sockstun_cfg,
            serial=serial,
            logger=sockstun_logger,
        )
        if not ok:
            print("ERROR: Sockstun install failed.")
            return

        # refresh serial after potential install / device change
        serial = getattr(backend, "last_started_serial", None) or self._ensure_ldplayer_serial(backend, instance_name)

        self._launch_sockstun(instance_name, backend, sockstun_cfg)

        if serial and is_sockstun_installed(backend=backend, serial=serial, config=sockstun_cfg, logger=sockstun_logger):
            try:
                ok_proxy, proxy_line = set_sockstun_proxy(
                    serial=serial, adb=backend.adb, config=sockstun_cfg, logger=sockstun_logger
                )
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
                    print(f"Sockstun device IP: {ip}")
            else:
                print("WARNING: Sockstun opened but proxy could not be set.")
        else:
            print("WARNING: Sockstun installed, but no ADB serial to set/verify proxy.")

    def install_telegram(self):
        backend = self.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return

        instance_name = self.config.ldplayer.default_instance
        if not instance_name:
            print("ERROR: No LDPlayer instance configured.")
            return

        tg_logger = self.logger.getChild("telegram")
        tg_cfg = load_telegram_config()

        # Quick installed check first; if already installed we allow launch even if IP not whitelisted.
        serial = self._get_any_serial(backend) or self._ensure_ldplayer_serial(backend, instance_name)
        already_installed = is_telegram_installed(backend=backend, serial=serial, config=tg_cfg, logger=tg_logger)

        if not already_installed:
            print("Checking proxy IP...")
            allowed, device_ip, host_ip, reason = check_proxy_ip_allowed(
                tg_cfg, tg_logger, adb=backend.adb, serial=serial
            )
            if not allowed:
                print("Blocked: proxy is not active.")
                if reason == "blocked-ip-match-host":
                    print("Device IP matches host IP.")
                elif reason == "blocked-device-ip-missing":
                    print("Device IP missing.")
                elif reason == "blocked-host-ip-missing":
                    print("Host IP missing.")
                else:
                    print("Proxy check failed.")
                print("Telegram install/open aborted.")
                tg_logger.error(
                    "Telegram blocked by proxy gate: device_ip=%s host_ip=%s reason=%s",
                    device_ip,
                    host_ip,
                    reason,
                )
                return
            if device_ip:
                print(f"Device IP: {device_ip}")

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
            return

        # refresh serial after launch attempts
        serial = getattr(backend, "last_started_serial", None) or self._get_any_serial(backend)
        success, err = start_controller(adb=backend.adb, serial=serial, logger=tg_logger)
        if success:
            print("Telegram ready: SMS code screen detected.")
        else:
            print(f"Telegram failed: {err or 'unknown error'}.")

    def activate_fivesim(self):
        cfg = load_fivesim_config()
        svc = FiveSimService(cfg)
        print("\n=== 5sim ===")
        print("1) Check balance")
        print("2) Buy number")
        print("3) Check SMS for active order")
        print("4) Cancel order")
        print("5) Finish/mark success")
        print("6) Show stored active orders")
        print("q) Back")
        choice = input("Select 5sim action: ").strip().lower()
        if choice == "1":
            self._fivesim_balance(svc)
        elif choice == "2":
            self._fivesim_buy_number(svc, cfg)
        elif choice == "3":
            self._fivesim_check_sms(svc)
        elif choice == "4":
            self._fivesim_cancel_order(svc)
        elif choice == "5":
            self._fivesim_finish_order(svc)
        elif choice == "6":
            self._fivesim_show_orders()
        else:
            print("Back.")

    # 5sim helpers --------------------------------------------------------
    def _fivesim_balance(self, svc: FiveSimService) -> None:
        try:
            balance = svc.get_balance()
            if balance is None:
                print("Could not read balance.")
                return
            print(f"Balance: {balance}")
        except Exception as exc:
            print(f"5sim error: {exc}")

    def _fivesim_buy_number(self, svc: FiveSimService, cfg) -> None:
        country = input(f"Country [{cfg.default_country}]: ").strip() or cfg.default_country
        product = input(f"Product [{cfg.default_product}]: ").strip() or cfg.default_product
        operator = input(f"Operator [{cfg.default_operator}]: ").strip() or cfg.default_operator

        try:
            number = svc.get_number(country=country, product=product, operator=operator)
        except Exception as exc:
            print(f"5sim error: {exc}")
            return

        proxy_line = self._first_proxy_line()
        tg_pkg = os.getenv("TELEGRAM_PACKAGE", "org.telegram.messenger.web")
        record_path = create_account_record(
            phone_number=number.phone_number,
            order_id=number.order_id or "unknown-order",
            proxy_line=proxy_line,
            package=tg_pkg,
            country=number.country or country,
            service=number.product or product,
            operator=number.operator or operator,
            price=number.price,
            status=number.status or "NUMBER_RESERVED",
        )
        upsert_order(number)
        print(f"Number: {number.phone_number} (order {number.order_id})")
        print(f"Account record: {record_path}")

    def _fivesim_check_sms(self, svc: FiveSimService) -> None:
        order_id, phone_key = self._resolve_order_id()
        if not order_id:
            print("No order selected.")
            return
        try:
            sms, code = svc.get_sms(order_id)
        except Exception as exc:
            print(f"5sim error: {exc}")
            return
        if not sms:
            print("No SMS yet.")
            return
        last = sms[-1]
        print(f"Latest SMS: {last.sender or 'unknown'} -> {last.text}")
        if code:
            print(f"Code: {code}")
        update_order_status(order_id, status="SMS_RECEIVED", sms=sms, code=code)
        if phone_key and code:
            update_account_record(
                phone_key,
                {"status": "CODE_RECEIVED", "telegram": {"code_received": True}, "sms_code": code},
            )

    def _fivesim_cancel_order(self, svc: FiveSimService) -> None:
        order_id, phone_key = self._resolve_order_id()
        if not order_id:
            print("No order selected.")
            return
        try:
            ok = svc.cancel_order(order_id)
        except Exception as exc:
            print(f"5sim error: {exc}")
            return
        update_order_status(order_id, status="CANCELED")
        if phone_key:
            update_account_record(phone_key, {"status": "CANCELED"})
        print("Canceled." if ok else "Cancel request sent (check status).")

    def _fivesim_finish_order(self, svc: FiveSimService) -> None:
        order_id, phone_key = self._resolve_order_id()
        if not order_id:
            print("No order selected.")
            return
        try:
            ok = svc.finish_order(order_id)
        except Exception as exc:
            print(f"5sim error: {exc}")
            return
        update_order_status(order_id, status="FINISHED")
        if phone_key:
            update_account_record(phone_key, {"status": "FINISHED"})
        print("Marked as finished." if ok else "Finish request sent (check status).")

    def _fivesim_show_orders(self) -> None:
        orders = list_orders(active_only=False)
        if not orders:
            print("No orders stored.")
            return
        print("Stored orders:")
        for o in orders:
            print(
                f"- {o.get('order_id')} {o.get('phone_number')} "
                f"{o.get('country')}/{o.get('operator')} {o.get('product')} "
                f"status={o.get('status')}"
            )

    def _resolve_order_id(self) -> tuple[str | None, str | None]:
        current = get_current_account() or {}
        phone_key = current.get("phone_key")
        if phone_key:
            record = load_current_account_record() or {}
            return record.get("order_id"), phone_key
        orders = list_orders(active_only=True)
        if not orders:
            return None, None
        if len(orders) == 1:
            o = orders[0]
            return o.get("order_id"), None
        print("Select order id:")
        for idx, o in enumerate(orders, start=1):
            print(f"{idx}) {o.get('order_id')} {o.get('phone_number')} status={o.get('status')}")
        choice = input("Enter number: ").strip()
        try:
            sel = int(choice) - 1
            if 0 <= sel < len(orders):
                o = orders[sel]
                return o.get("order_id"), None
        except Exception:
            pass
        return None, None

    def _first_proxy_line(self) -> str | None:
        proxy_path = Path("app/features/proxy/proxy-list.txt")
        if proxy_path.exists():
            for line in proxy_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line:
                    return line
        return None

    def config_my_telegram(self):
        from app.features.my_telegram import start_my_telegram_flow

        backend = self.device_manager.backends.get("ldplayer")
        serial = None
        if backend:
            serial = self._get_any_serial(backend) or getattr(backend, "last_started_serial", None)
        start_my_telegram_flow(
            backend=backend,
            instance_name=self.config.ldplayer.default_instance,
            adb=backend.adb if backend else None,
            serial=serial,
            logger=self.logger.getChild("my_telegram"),
        )

    def create_telegram_session(self):
        from app.features.telegram.session import create_session

        logger = self.logger.getChild("telegram_session")
        ok = create_session(logger=logger)
        if not ok:
            print("Telegram session creation failed or was skipped.")

    def exit_app(self):
        self.running = False
        print("Bye!")

    # Helpers -------------------------------------------------------------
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
        print("1) New job")
        print("2) Run cycle")
        print("3) Proxy manager")
        print("4) Emulator manager")
        print("5) Settings")
        print("6) Diagnostics")
        print("7) Exit")
        print("8) Test LDPlayer (launch + ADB check)")
        print("9) Start Postern")
        print("10) Install Sockstun")
        print("11) Telegram (install/open)")
        print("12) Activate 5sim")
        print("13) Config my.telegram")
        print("14) Create Telegram session")

    def _launch_postern(self, instance_name: str, backend):
        pkg = os.getenv("POSTERN_PACKAGE", "com.tunnelworkshop.postern")
        serial = self._get_any_serial(backend)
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

    def _launch_sockstun(self, instance_name: str, backend, config):
        pkg = config.package
        serial = self._get_any_serial(backend)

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
