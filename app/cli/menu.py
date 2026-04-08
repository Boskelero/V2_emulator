from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, Dict

from app.features.emulator.manager import DeviceManager
from app.features.proxy.service import ProxyManager
from app.jobs.service import JobService
from app.workflows.cycle_runner import CycleRunner
from app.workflows.diagnostics import Diagnostics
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
from app.features.my_telegram.controller import start_my_telegram_flow
from app.features.my_telegram.api_form import api_form_stub
from app.features.my_telegram.http_fallback import run_http_fallback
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
            "1": self.new_job,
            "2": self.run_cycle,
            "3": self.proxy_manager_menu,
            "4": self.emulator_manager_menu,
            "5": self.settings_menu,
            "6": self.run_diagnostics,
            "7": self.setup_ldplayer_template,
            "8": self.test_ldplayer,
            "9": self.install_sockstun,
            "10": self.install_telegram,
            "11": self.setup_proxy_and_telegram,
            "12": self.activate_fivesim,
            "13": self.login_my_telegram,
            "14": self.set_api_title_short,
            "15": self.test_ldplayer_hard_reset,
            "16": self.run_http_my_telegram,
            "17": self.run_full_workflow_stub,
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
    def new_job(self):
        name = input("Job name (blank for 'unnamed'): ").strip() or "unnamed"
        job = self.job_service.create_job(name)
        print(f"Created job {job.id} ({job.name}) status={job.status}")

    def run_cycle(self):
        result = self.cycle_runner.run_once()
        self._print_cycle_result(result)

    def run_full_workflow_stub(self):
        result = self.cycle_runner.run_workflow()
        self._print_cycle_result(result)

    def proxy_manager_menu(self):
        proxy_path = self.proxy_manager.proxy_list_path
        while True:
            print("\n=== Proxy Manager ===")
            print(f"File: {proxy_path}")
            print("1) Show total proxies")
            print("2) Add proxies (host:port or host:port:user:pass), blank line to finish")
            print("3) Show first 5 proxies")
            print("4) Reset current proxy (remove SocksTun + consume proxy)")
            print("q) Back")
            choice = input("Select: ").strip().lower()
            if choice == "1":
                total = self.proxy_manager.file_count()
                print(f"Total proxies: {total}")
            elif choice == "2":
                print("Paste proxies, one per line. Blank line to finish:")
                lines: list[str] = []
                while True:
                    line = input().strip()
                    if not line:
                        break
                    lines.append(line)
                added = self.proxy_manager.file_add_proxies(lines)
                print(f"Added {added} new proxies.")
            elif choice == "3":
                first = self.proxy_manager.file_first_lines(5)
                if not first:
                    print("No proxies found.")
                else:
                    print("First proxies:")
                    for ln in first:
                        print(f"- {ln}")
            elif choice == "4":
                self._reset_proxy_flow()
            elif choice in {"q", "quit", "back"}:
                return
            else:
                print("Invalid selection.")

    def setup_ldplayer_template(self):
        backend = self.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return False
        if any(inst.name == self.template_name for inst in backend.list_instances()):
            print(f"Template '{self.template_name}' already exists. Keep it read-only.")
            return True

        print(f"Creating template instance '{self.template_name}' ...")
        created = backend.create_instance(self.template_name, resolution=(1080, 1920, 480))
        if not created:
            print("Template creation failed.")
            return False

        print("\nTemplate created. Configure it once:")
        _print_adb_enable_steps()
        print("Template will launch now so you can enable settings inside Android...")
        backend.launch_no_adb(self.template_name, timeout=60)
        input("Press Enter after enabling ADB/local connection, enabling root, and closing the emulator window...")
        backend.stop(self.template_name)
        print("Template setup done. It will be used for future clones.")
        try:
            from app.core.env import upsert_env
            upsert_env({"LDPLAYER_TEMPLATE": self.template_name})
        except Exception:
            pass
        return True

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

    def setup_proxy_and_telegram(self):
        ok = self.install_sockstun()
        if ok is False:
            print("Telegram skipped because proxy setup failed.")
            return
        self.install_telegram()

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
            return False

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
                return False
            if ok_proxy:
                proxy_label = proxy_line or "unknown proxy"
                if already_installed:
                    print(f"SUCCESS: Sockstun already installed; proxy set to {proxy_label}.")
                else:
                    print(f"SUCCESS: Sockstun installed and opened; proxy set to {proxy_label}.")
                ip = verify_ip(adb=backend.adb, serial=serial)
                if not ip:
                    self.sockstun_ready = False
                    print("WARNING: IP check failed on device (no host fallback). Proxy readiness not confirmed.")
                else:
                    self.sockstun_ready = True
                    self.sockstun_ip = ip
                    print(f"Sockstun device IP: {ip}")
            else:
                self.sockstun_ready = False
                print("WARNING: Sockstun opened but proxy could not be set.")
        else:
            self.sockstun_ready = False
            print("WARNING: Sockstun installed, but no ADB serial to set/verify proxy.")
            return False

        return True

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

    def _reset_proxy_flow(self):
        from app.features.sockstun.reset_proxy import reset_proxy_flow

        backend = self.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return

        instance_name = self.config.ldplayer.default_instance
        if not instance_name:
            print("ERROR: No LDPlayer instance configured.")
            return

        serial = self._get_any_serial(backend) or self._ensure_ldplayer_serial(backend, instance_name)

        reset_proxy_flow(
            backend=backend,
            instance_name=instance_name,
            config=self.sockstun_cfg,
            serial=serial,
            logger=self.logger.getChild("proxy.reset"),
        )

    def login_my_telegram(self):
        backend = self.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return False

        instance_name = self.config.ldplayer.default_instance
        if not instance_name:
            print("ERROR: No LDPlayer instance configured.")
            return False

        serial = self._get_any_serial(backend) or self._ensure_ldplayer_serial(backend, instance_name)
        if not serial:
            print("ERROR: No ADB device available. Launch LDPlayer and retry.")
            return False

        logger = self.logger.getChild("my_telegram")
        ok = start_my_telegram_flow(
            backend=backend,
            instance_name=instance_name,
            adb=backend.adb,
            serial=serial,
            logger=logger,
        )
        if not ok:
            print("my.telegram login was skipped or failed.")
            return False

        print("Logged into my.telegram (login phase complete).")

        chain = input("Run API title/short flow now? [y/N]: ").strip().lower()
        if chain == "y":
            return self.set_api_title_short()
        return True

    def set_api_title_short(self):
        backend = self.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return False

        instance_name = self.config.ldplayer.default_instance
        if not instance_name:
            print("ERROR: No LDPlayer instance configured.")
            return False

        serial = self._get_any_serial(backend) or self._ensure_ldplayer_serial(backend, instance_name)
        if not serial:
            print("ERROR: No ADB device available. Launch LDPlayer and retry.")
            return False

        logger = self.logger.getChild("my_telegram.api")
        ok, reason = api_form_stub(adb=backend.adb, serial=serial, logger=logger)
        if ok:
            print("my.telegram API title/short flow completed.")
            return True
        print(f"my.telegram API flow failed (reason={reason or 'unknown'}).")
        if reason == "browser_error_popup":
            print("Switching to HTTP fallback...")
            return self.run_http_my_telegram(auto=True)
        return False

    def run_http_my_telegram(self, auto: bool = False):
        """
        Manual CLI option 16 or auto fallback when browser create-app shows ERROR.
        """
        logger = self.logger.getChild("my_telegram.http")
        ok, msg = run_http_fallback(logger=logger)
        prefix = "AUTO" if auto else "CLI"
        if ok:
            print(f"{prefix} HTTP fallback succeeded: {msg or ''}".strip())
        else:
            print(f"{prefix} HTTP fallback failed: {msg or 'unknown'}")
        return ok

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
        print("1) New job")
        print("2) Run cycle")
        print("3) Proxy manager")
        print("4) Emulator manager")
        print("5) Settings")
        print("6) Diagnostics")
        print("7) Setup LDPlayer template (first-time setup)")
        print("8) Create runtime from template + test ADB")
        print("9) Setup proxy (Sockstun + verify IP)")
        print("10) Telegram (install/open) [requires proxy ready]")
        print("11) Setup proxy then Telegram")
        print("12) Activate 5sim")
        print("13) Login to my.telegram")
        print("14) Set API title and short")
        print("15) Test LDPlayer hard reset (clone from template)")
        print("16) my telegram http request")
        print("17) Run full workflow")
        print("0/q) Exit")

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
