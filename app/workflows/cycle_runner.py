from __future__ import annotations

import time
import subprocess
from datetime import datetime, timezone
from dataclasses import dataclass
from typing import Optional, Dict, Any, Tuple

from app.features.telegram import (
    ensure_telegram_installed,
    load_telegram_config,
)
from app.features.telegram.flow.controller import start_controller
from app.features.browser.controller import (
    browser_setup_controller,
    browser_warmup_controller,
    browser_close_tabs_controller,
)
from app.features.browser.actions.state_store import load_browser_state, save_browser_state
from app.features.sockstun import ensure_sockstun_installed, load_sockstun_config
from app.features.sockstun.set_proxy import set_proxy as set_sockstun_proxy
from app.features.sockstun.verify_ip import verify_ip
from app.features.telegram import check_proxy_ip_allowed
from app.adb.client import ADBClient
from app.features.my_telegram.controller import start_my_telegram_flow
from app.features.session.controller import build_session


@dataclass
class CycleResult:
    status: str  # "success" | "partial" | "failed"
    reason: str
    attempts: int
    failures: int
    hard_reset_used: bool
    runtime_instance: Optional[str] = None
    serial: Optional[str] = None
    account_state: Optional[str] = None
    partial_reason: Optional[str] = None
    stop_reason: Optional[str] = None
    phone_key: Optional[str] = None
    preserve_runtime: bool = False
    tg_logged_in: bool = False
    session_ready: bool = False
    mytelegram_ready: bool = False
    extra: Dict[str, Any] = None


class CycleRunner:
    """Coordinates the full Telegram onboarding workflow with retries and one hard reset."""

    def __init__(self, job_service, device_manager, proxy_manager, logger, template_name: str):
        self.job_service = job_service
        self.device_manager = device_manager
        self.proxy_manager = proxy_manager
        self.logger = logger
        self.template_name = template_name or "LDPlayer_template"

    # Public --------------------------------------------------------------
    def run_once(self) -> CycleResult:
        return self.run_workflow()

    def run_workflow(self) -> CycleResult:
        backend = self.device_manager.backends.get("ldplayer")
        if not backend:
            result = CycleResult(status="failed", reason="no_ldplayer_backend", attempts=0, failures=0, hard_reset_used=False, stop_reason="no_ldplayer_backend")
            self._record_cycle_outcome(result)
            return result

        # Keep only template + at most one runtime: remove stale non-template instances before starting.
        preserved = self._collect_preserved_runtime_names()
        skip = {self.template_name, *preserved}
        self._cleanup_runtimes(backend, skip_names=skip)

        attempts = 0
        failures = 0
        hard_reset_used = False
        runtime_name = None
        serial = None
        last_proxy_line = None

        while True:
            attempts += 1

            # 1) Ensure runtime exists by cloning template (only when we don't have a current runtime)
            if not runtime_name:
                ok, runtime_name, serial, clone_reason = self._ensure_runtime(backend)
                if not ok or not runtime_name:
                    result = CycleResult(
                        status="failed",
                        reason=f"runtime_clone_failed:{clone_reason}",
                        attempts=attempts,
                        failures=failures,
                        hard_reset_used=hard_reset_used,
                        runtime_instance=runtime_name,
                        serial=serial,
                        stop_reason="runtime_clone_failed",
                    )
                    self._cleanup_runtimes(backend, skip_names=skip)
                    self._record_cycle_outcome(result)
                    return result
            current_runtime = runtime_name

            # 2) Runtime readiness (ADB shell usable)
            ready, ready_reason, serial = self._wait_for_runtime_ready(backend, serial)
            if not ready:
                if ready_reason == "runtime_shell_unresponsive":
                    failures += 1
                    self.logger.warning(
                        "Runtime shell is unresponsive (serial=%s runtime=%s); retiring runtime and retrying fresh clone (failure_count=%s).",
                        serial,
                        runtime_name,
                        failures,
                    )
                    self._retire_runtime(backend, current_runtime)
                    runtime_name = None
                    serial = None
                    if failures >= 5:
                        result = CycleResult(
                            status="failed",
                            reason="runtime_shell_unresponsive_retries_exhausted",
                            attempts=attempts,
                            failures=failures,
                            hard_reset_used=hard_reset_used,
                            runtime_instance=current_runtime,
                            serial=None,
                            stop_reason="runtime_shell_unresponsive",
                        )
                        self._record_cycle_outcome(result)
                        return result
                    continue

                result = CycleResult(
                    status="failed",
                    reason=f"runtime_not_ready:{ready_reason}",
                    attempts=attempts,
                    failures=failures,
                    hard_reset_used=hard_reset_used,
                    runtime_instance=runtime_name,
                    serial=serial,
                    stop_reason="runtime_not_ready",
                )
                self._record_cycle_outcome(result)
                return result

            # 3) Proxy setup
            proxy_ok, proxy_reason, proxy_line = self._setup_proxy(backend, runtime_name, serial)
            if proxy_line:
                last_proxy_line = proxy_line
            if not proxy_ok:
                stop_reason = proxy_reason or "proxy_failed"
                # Treat ip_verify_failed and proxy_consumed as recoverable; no_proxies is terminal.
                if stop_reason == "no_proxies":
                    print("No proxies left in proxy-list.txt. Please add more proxies.")
                    result = CycleResult(
                        status="failed",
                        reason=stop_reason,
                        attempts=attempts,
                        failures=failures,
                        hard_reset_used=hard_reset_used,
                        runtime_instance=runtime_name,
                        serial=serial,
                        stop_reason="no_proxies",
                    )
                    self._record_cycle_outcome(result)
                    return result

                if stop_reason in {"ip_verify_failed", "proxy_consumed", "proxy_failed", "proxy_blocked"}:
                    self.logger.warning("Proxy setup failed (%s); uninstalling Sockstun and retrying...", stop_reason)
                    self._uninstall_sockstun(backend, serial)
                    failures += 1
                    self.logger.info("Retrying workflow (failure_count=%s, hard_reset_used=%s)", failures, hard_reset_used)
                    continue

                # Fallback: treat other proxy errors as terminal
                result = CycleResult(
                    status="failed",
                    reason=stop_reason,
                    attempts=attempts,
                    failures=failures,
                    hard_reset_used=hard_reset_used,
                    runtime_instance=runtime_name,
                    serial=serial,
                    stop_reason=stop_reason,
                )
                self._record_cycle_outcome(result)
                return result

            # 4) Browser setup/warmup readiness
            browser_ready, browser_reason = self._ensure_browser_ready(
                backend=backend,
                runtime_name=runtime_name,
                serial=serial,
            )
            if not browser_ready:
                result = CycleResult(
                    status="failed",
                    reason=browser_reason or "browser_ready_failed",
                    attempts=attempts,
                    failures=failures,
                    hard_reset_used=hard_reset_used,
                    runtime_instance=runtime_name,
                    serial=serial,
                    stop_reason=browser_reason or "browser_ready_failed",
                )
                self._record_cycle_outcome(result)
                return result

            # Best-effort browser tab cleanup before Telegram interactions.
            self._cleanup_browser_tabs_before_telegram(backend=backend, serial=serial)

            # 5) Telegram flow
            tg_ok, tg_reason = self._run_telegram_flow(backend, runtime_name, serial)
            if tg_ok:
                if last_proxy_line:
                    self._persist_proxy_to_account(last_proxy_line)
                result = self._handle_telegram_success(backend=backend, runtime_name=runtime_name, serial=serial)
                result.attempts = attempts
                result.failures = failures
                result.hard_reset_used = hard_reset_used
                result.runtime_instance = runtime_name
                result.serial = serial
                self._record_cycle_outcome(result)
                return result

            failures += 1
            self.logger.info("Telegram flow failed (reason=%s). failure_count=%s", tg_reason, failures)

            # Stop reasons we surface directly (no retries)
            if tg_reason in {"no_proxies", "no_number", "no_balance"}:
                result = CycleResult(
                    status="failed",
                    reason=tg_reason,
                    attempts=attempts,
                    failures=failures,
                    hard_reset_used=hard_reset_used,
                    runtime_instance=runtime_name,
                    serial=serial,
                    stop_reason=tg_reason,
                )
                self._mark_account_failed(tg_reason)
                self._cleanup_runtimes(backend, skip_names=skip)
                self._record_cycle_outcome(result)
                return result

            if failures >= 10 and not hard_reset_used:
                self.logger.info("Reached 5 failures; performing one-time hard reset (clone fresh runtime).")
                self._retire_runtime(backend, current_runtime)
                runtime_name = None
                serial = None
                hard_reset_used = True
                failures = 0
                continue

            # Retry loop (keep current runtime; lower layers already cleaned apps/proxy line)
            self.logger.info("Retrying workflow (failure_count=%s, hard_reset_used=%s)", failures, hard_reset_used)

    # Internal helpers ----------------------------------------------------
    def _ensure_browser_ready(self, backend, runtime_name: Optional[str], serial: Optional[str]) -> Tuple[bool, Optional[str]]:
        if not runtime_name:
            return False, "browser_runtime_missing"
        if not serial:
            return False, "browser_no_adb_serial"
        adb = getattr(backend, "adb", None)
        if not adb:
            return False, "browser_no_adb_client"

        browser_state = load_browser_state(runtime_name, logger=self.logger.getChild("browser"))
        browser_block = browser_state.get("browser") or {}
        warmup_block = browser_block.get("warmup") or {}

        configured = bool(browser_block.get("configured", False))
        warmed_up = bool(warmup_block.get("is_warmed_up", False))

        if configured and warmed_up:
            self.logger.info("Browser already ready for runtime '%s' (configured + warmed_up).", runtime_name)
            return True, None

        setup_ok, setup_reason = self._ensure_browser_setup(
            backend=backend,
            runtime_name=runtime_name,
            serial=serial,
            configured=configured,
        )
        if not setup_ok:
            return False, setup_reason or "browser_setup_failed"

        warmup_ok, warmup_reason = self._ensure_browser_warmup(
            backend=backend,
            runtime_name=runtime_name,
            serial=serial,
            warmed_up=warmed_up,
        )
        if not warmup_ok:
            return False, warmup_reason or "browser_warmup_failed"

        return True, None

    def _cleanup_browser_tabs_before_telegram(self, *, backend, serial: Optional[str]) -> None:
        if not serial:
            self.logger.warning("Browser tab cleanup skipped before Telegram: missing serial.")
            return
        try:
            self.logger.info("Closing browser tabs before Telegram flow...")
            ok = browser_close_tabs_controller(
                adb=backend.adb,
                serial=serial,
                logger=self.logger.getChild("browser.tabs"),
            )
            if ok:
                self.logger.info("Browser tab cleanup before Telegram completed.")
            else:
                self.logger.warning("Browser tab cleanup before Telegram not fully confirmed; continuing.")
        except Exception as exc:
            self.logger.warning("Browser tab cleanup before Telegram failed (non-fatal): %s", exc)

    def _ensure_browser_setup(
        self,
        *,
        backend,
        runtime_name: str,
        serial: str,
        configured: bool,
    ) -> Tuple[bool, Optional[str]]:
        if configured:
            self.logger.info("Browser setup already configured for runtime '%s'. Skipping setup.", runtime_name)
            return True, None

        self.logger.info("Browser setup missing for runtime '%s'. Running setup now...", runtime_name)
        ok = browser_setup_controller(
            adb=backend.adb,
            serial=serial,
            logger=self.logger.getChild("browser.setup"),
            emulator_name=runtime_name,
        )
        if not ok:
            self.logger.warning("Browser setup failed for runtime '%s'.", runtime_name)
            return False, "browser_setup_failed"

        state_after = load_browser_state(runtime_name, logger=self.logger.getChild("browser"))
        if not bool((state_after.get("browser") or {}).get("configured", False)):
            self.logger.warning(
                "Browser setup returned success but state not marked configured for runtime '%s'.",
                runtime_name,
            )
            return False, "browser_setup_state_not_persisted"
        return True, None

    def _ensure_browser_warmup(
        self,
        *,
        backend,
        runtime_name: str,
        serial: str,
        warmed_up: bool,
    ) -> Tuple[bool, Optional[str]]:
        if warmed_up:
            self.logger.info("Browser warmup already complete for runtime '%s'. Skipping warmup.", runtime_name)
            return True, None

        self.logger.info("Browser warmup missing for runtime '%s'. Running warmup now...", runtime_name)
        ok = browser_warmup_controller(
            adb=backend.adb,
            serial=serial,
            logger=self.logger.getChild("browser.warmup"),
            emulator_name=runtime_name,
        )
        if not ok:
            self.logger.warning("Browser warmup failed for runtime '%s'.", runtime_name)
            return False, "browser_warmup_failed"

        state_after = load_browser_state(runtime_name, logger=self.logger.getChild("browser"))
        warmup = ((state_after.get("browser") or {}).get("warmup") or {})
        if not bool(warmup.get("is_warmed_up", False)):
            self.logger.warning(
                "Browser warmup returned success but state not marked warmed_up for runtime '%s'.",
                runtime_name,
            )
            return False, "browser_warmup_state_not_persisted"
        return True, None

    def _ensure_runtime(self, backend) -> Tuple[bool, Optional[str], Optional[str], Optional[str]]:
        ok, info = backend.hard_reset_instance(
            name=None,
            template_name=self.template_name,
            wait_for_adb=True,
            stop_timeout=10,
            remove_old=False,
        )
        runtime = info.get("new_instance") if isinstance(info, dict) else None
        serial = info.get("serial") if isinstance(info, dict) else None
        reason = info.get("reason") if isinstance(info, dict) else "unknown"
        if not ok or not runtime:
            return False, runtime, serial, reason
        return True, runtime, serial, None

    def _setup_proxy(self, backend, instance_name: str, serial: Optional[str]) -> Tuple[bool, Optional[str], Optional[str]]:
        sockstun_cfg = load_sockstun_config()
        proxy_list_path = sockstun_cfg.proxy_list_path
        serial = serial or getattr(backend, "last_started_serial", None)
        if not serial:
            # try to grab any device
            try:
                devices = backend.adb.devices()
                serial = devices[0] if devices else None
            except Exception:
                serial = None
        if not serial:
            return False, "no_adb_serial", None

        # Install/open sockstun and set proxy
        ok = ensure_sockstun_installed(
            backend=backend,
            instance_name=instance_name,
            config=sockstun_cfg,
            serial=serial,
            logger=self.logger.getChild("sockstun"),
        )
        if not ok:
            return False, "sockstun_install_failed", None

        self._launch_sockstun(instance_name, backend, sockstun_cfg, serial)
        time.sleep(3.0)  # allow UI to settle before tapping proxy fields

        sock_logger = self.logger.getChild("sockstun")

        proxy_line_used: Optional[str] = None

        # Load first proxy line
        def _first_proxy() -> Optional[str]:
            if not proxy_list_path.exists():
                return None
            for line in proxy_list_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    return line.strip()
            return None

        proxy_line_used = _first_proxy()
        if not proxy_line_used:
            return False, "no_proxies", None

        final_reason = "proxy_failed"
        last_verify_ip = None
        last_check_reason = None
        last_host_ip = None

        for attempt in (1, 2):
            try:
                proxy_ok, proxy_line = set_sockstun_proxy(
                    serial=serial, adb=backend.adb, config=sockstun_cfg, logger=sock_logger
                )
                if proxy_line:
                    proxy_line_used = proxy_line
            except Exception as exc:
                sock_logger.error("Proxy set failed (attempt %s): %s", attempt, exc)
                proxy_ok = False
            if proxy_ok:
                sock_logger.info(
                    "Proxy set ok (attempt=%s) proxy_line=%s. Running verification gate...",
                    attempt,
                    proxy_line_used,
                )

                ip = verify_ip(adb=backend.adb, serial=serial, print_result=False)
                last_verify_ip = ip
                sock_logger.info("verify_ip result (attempt=%s): ip=%s", attempt, ip)
                if not ip:
                    final_reason = "ip_verify_failed"
                else:
                    allowed, device_ip, host_ip, reason = check_proxy_ip_allowed(
                        load_telegram_config(),
                        self.logger.getChild("telegram"),
                        adb=backend.adb,
                        serial=serial,
                    )
                    last_check_reason = reason
                    last_host_ip = host_ip
                    sock_logger.info(
                        "check_proxy_ip_allowed (attempt=%s): allowed=%s device_ip=%s host_ip=%s reason=%s",
                        attempt,
                        allowed,
                        device_ip,
                        host_ip,
                        reason,
                    )
                    if allowed:
                        verified_ip = device_ip or ip
                        sock_logger.info(
                            "Proxy verification gate passed (attempt=%s): verified_ip=%s host_ip=%s",
                            attempt,
                            verified_ip,
                            host_ip,
                        )
                        self._persist_proxy_verification_state(
                            runtime_name=instance_name,
                            verified_ip=verified_ip,
                            host_ip=host_ip,
                            proxy_line=proxy_line_used,
                        )
                        return True, None, proxy_line_used
                    final_reason = "proxy_failed"
            else:
                final_reason = "proxy_failed"

            if attempt == 1:
                sock_logger.info(
                    "Proxy not verified after attempt %s (reason=%s). Retrying after relaunch...",
                    attempt,
                    final_reason,
                )
                self._launch_sockstun(instance_name, backend, sockstun_cfg, serial)
                time.sleep(3.0)

        # Proxy could not be verified after retries -> consume current proxy line.
        if proxy_line_used:
            self._remove_proxy_line(proxy_list_path, proxy_line_used)
            print(f"Proxy was removed after failed verification gate: {proxy_line_used}")
            sock_logger.warning(
                "Proxy consumed after failed verification gate: proxy=%s final_reason=%s verify_ip=%s check_reason=%s host_ip=%s",
                proxy_line_used,
                final_reason,
                last_verify_ip,
                last_check_reason,
                last_host_ip,
            )
            return False, "proxy_consumed", proxy_line_used

        return False, final_reason, proxy_line_used

    def _remove_proxy_line(self, path, proxy_line: str) -> None:
        try:
            if not path.exists():
                return
            lines = path.read_text(encoding="utf-8").splitlines()
            new_lines = []
            removed = False
            for line in lines:
                if not removed and line.strip() == proxy_line.strip():
                    removed = True
                    continue
                new_lines.append(line)
            path.write_text("\n".join(new_lines) + ("\n" if new_lines else ""), encoding="utf-8")
        except Exception:
            pass

    def _wait_for_runtime_ready(self, backend, serial: Optional[str], timeout: int = 90, interval: int = 3) -> Tuple[bool, str, Optional[str]]:
        """
        Ensure runtime is ready enough for workflow progress.
        Primary ready:
          - get-state == device
          - sys.boot_completed in {1, true}
          - shell echo ok == ok
        Fallback ready:
          - get-state == device
          - shell pm path android succeeds
          - echo works OR alternate shell command works
        Returns (ok, reason, serial).
        """
        adb_path = str(getattr(backend, "adb").adb_path)
        serial = serial or getattr(backend, "last_started_serial", None)
        if not serial:
            try:
                devices = backend.adb.devices()
                serial = devices[0] if devices else None
            except Exception:
                serial = None
        if not serial:
            return False, "no_serial", None

        def _run(args, t=8):
            try:
                proc = subprocess.run(args, capture_output=True, text=True, timeout=t)
                return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
            except subprocess.TimeoutExpired:
                return None, "", "timeout"
            except Exception as exc:
                return None, "", str(exc)

        def _is_timeout(rc_value, err_value: str) -> bool:
            return rc_value is None and (err_value or "").strip().lower() == "timeout"

        def _run_plain(args: list[str], t: int = 8):
            try:
                proc = subprocess.run(args, capture_output=True, text=True, timeout=t)
                return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
            except subprocess.TimeoutExpired:
                return None, "", "timeout"
            except Exception as exc:
                return None, "", str(exc)

        def _quick_shell_probe(probe_serial: str, probe_timeout: int = 16, probe_interval: int = 2) -> Tuple[bool, str]:
            probe_end = time.time() + probe_timeout
            while time.time() < probe_end:
                p_rc, p_out, _ = _run([adb_path, "-s", probe_serial, "get-state"])
                if p_rc == 0 and p_out == "device":
                    p_echo_rc, p_echo_out, _ = _run([adb_path, "-s", probe_serial, "shell", "echo", "ok"], t=6)
                    p_pm_rc, p_pm_out, _ = _run([adb_path, "-s", probe_serial, "shell", "pm", "path", "android"], t=8)
                    if p_echo_rc == 0 and (p_echo_out or "").strip() == "ok":
                        return True, "ready_recovered_primary"
                    if p_pm_rc == 0 and bool((p_pm_out or "").strip()):
                        p_id_rc, p_id_out, _ = _run([adb_path, "-s", probe_serial, "shell", "id"], t=6)
                        if (p_echo_rc == 0 and (p_echo_out or "").strip() == "ok") or (p_id_rc == 0 and bool((p_id_out or "").strip())):
                            return True, "ready_recovered_fallback"
                time.sleep(probe_interval)
            return False, "probe_not_ready"

        attempt = 0
        last_logged_signature = None
        last_state = {"rc": None, "out": "", "err": ""}
        last_boot = {"rc": None, "out": "", "err": ""}
        last_echo = {"rc": None, "out": "", "err": ""}
        last_pm = {"rc": None, "out": "", "err": ""}
        last_alt = {"rc": None, "out": "", "err": ""}
        saw_device_state = False
        shell_attempt_count = 0
        shell_timeout_count = 0
        shell_success_seen = False

        end = time.time() + timeout
        while time.time() < end:
            attempt += 1
            max_attempts_est = max(1, int(timeout / max(1, interval)))

            rc, out, err = _run([adb_path, "-s", serial, "get-state"])
            last_state = {"rc": rc, "out": out, "err": err}
            state_device = rc == 0 and out == "device"
            saw_device_state = saw_device_state or state_device

            rc_boot = out_boot = err_boot = None
            rc_echo = out_echo = err_echo = None
            rc_pm = out_pm = err_pm = None
            rc_alt = out_alt = err_alt = None

            if state_device:
                rc_boot, out_boot, err_boot = _run(
                    [adb_path, "-s", serial, "shell", "getprop", "sys.boot_completed"]
                )
                shell_attempt_count += 1
                if _is_timeout(rc_boot, err_boot or ""):
                    shell_timeout_count += 1
                elif rc_boot == 0:
                    shell_success_seen = True

                rc_echo, out_echo, err_echo = _run([adb_path, "-s", serial, "shell", "echo", "ok"], t=6)
                shell_attempt_count += 1
                if _is_timeout(rc_echo, err_echo or ""):
                    shell_timeout_count += 1
                elif rc_echo == 0:
                    shell_success_seen = True

                rc_pm, out_pm, err_pm = _run([adb_path, "-s", serial, "shell", "pm", "path", "android"], t=8)
                shell_attempt_count += 1
                if _is_timeout(rc_pm, err_pm or ""):
                    shell_timeout_count += 1
                elif rc_pm == 0:
                    shell_success_seen = True

                if not (rc_echo == 0 and out_echo.strip() == "ok"):
                    rc_alt, out_alt, err_alt = _run([adb_path, "-s", serial, "shell", "id"], t=6)
                    shell_attempt_count += 1
                    if _is_timeout(rc_alt, err_alt or ""):
                        shell_timeout_count += 1
                    elif rc_alt == 0:
                        shell_success_seen = True
            else:
                out_boot = "skipped_not_device"
                out_echo = "skipped_not_device"
                out_pm = "skipped_not_device"
                out_alt = "skipped_not_device"

            last_boot = {"rc": rc_boot, "out": (out_boot or ""), "err": (err_boot or "")}
            last_echo = {"rc": rc_echo, "out": (out_echo or ""), "err": (err_echo or "")}
            last_pm = {"rc": rc_pm, "out": (out_pm or ""), "err": (err_pm or "")}
            last_alt = {"rc": rc_alt, "out": (out_alt or ""), "err": (err_alt or "")}

            boot_ready = state_device and rc_boot == 0 and (out_boot or "").strip().lower() in {"1", "true"}
            echo_ready = state_device and rc_echo == 0 and (out_echo or "").strip() == "ok"
            alt_shell_ready = state_device and rc_alt == 0 and bool((out_alt or "").strip())
            shell_ready = echo_ready or alt_shell_ready
            pm_ready = state_device and rc_pm == 0 and bool((out_pm or "").strip())

            best_ready = state_device and boot_ready and echo_ready
            fallback_ready = state_device and pm_ready and shell_ready

            signature = (
                state_device,
                boot_ready,
                echo_ready,
                alt_shell_ready,
                pm_ready,
                (out_boot or "").strip(),
                (out_echo or "").strip(),
                (out_pm or "").strip(),
            )
            should_log = attempt == 1 or attempt % 3 == 0 or signature != last_logged_signature
            if should_log:
                self.logger.info(
                    "Runtime ready check attempt=%s/%s serial=%s "
                    "get_state(rc=%s,out=%s,err=%s) "
                    "boot(rc=%s,out=%s,err=%s) "
                    "echo(rc=%s,out=%s,err=%s) "
                    "pm_path_android(rc=%s,out=%s,err=%s) "
                    "alt_shell_id(rc=%s,out=%s,err=%s)",
                    attempt,
                    max_attempts_est,
                    serial,
                    rc,
                    out,
                    err,
                    rc_boot,
                    out_boot,
                    err_boot,
                    rc_echo,
                    out_echo,
                    err_echo,
                    rc_pm,
                    out_pm,
                    err_pm,
                    rc_alt,
                    out_alt,
                    err_alt,
                )
                last_logged_signature = signature

            if best_ready:
                self.logger.info(
                    "Runtime ready (primary): serial=%s state=%s boot_completed=%s shell_echo=%s",
                    serial,
                    out,
                    (out_boot or "").strip(),
                    (out_echo or "").strip(),
                )
                return True, "ready", serial

            if fallback_ready:
                self.logger.info(
                    "Runtime ready (fallback): serial=%s state=%s pm_path_android_ok=%s shell_ok=%s boot_completed=%s",
                    serial,
                    out,
                    pm_ready,
                    shell_ready,
                    (out_boot or "").strip(),
                )
                return True, "ready_fallback", serial

            time.sleep(interval)

        shell_dead_candidate = (
            saw_device_state
            and shell_attempt_count > 0
            and not shell_success_seen
            and shell_timeout_count == shell_attempt_count
        )

        if shell_dead_candidate:
            self.logger.warning(
                "Runtime readiness timeout suggests shell-dead device (serial=%s). "
                "Attempting one-time ADB recovery (kill-server/start-server + quick probe)...",
                serial,
            )
            kill_rc, kill_out, kill_err = _run_plain([adb_path, "kill-server"], t=8)
            start_rc, start_out, start_err = _run_plain([adb_path, "start-server"], t=12)
            self.logger.info(
                "ADB recovery commands: kill-server(rc=%s,out=%s,err=%s) start-server(rc=%s,out=%s,err=%s)",
                kill_rc,
                kill_out,
                kill_err,
                start_rc,
                start_out,
                start_err,
            )

            # Best-effort reconnect toward known LDPlayer port when available.
            try:
                adb_port = getattr(backend, "last_started_adb_port", None)
                if adb_port and hasattr(backend, "_adb_connect_port"):
                    backend._adb_connect_port(adb_port)
            except Exception as exc:
                self.logger.debug("ADB reconnect via backend port failed: %s", exc)

            try:
                devices_after = backend.adb.devices()
            except Exception as exc:
                devices_after = []
                self.logger.debug("ADB devices listing failed after recovery: %s", exc)
            self.logger.info("ADB devices after recovery attempt: %s", devices_after)

            probe_serial = serial
            if devices_after and probe_serial not in devices_after:
                probe_serial = devices_after[0]
                self.logger.info(
                    "Runtime readiness recovery switching serial probe from %s to %s",
                    serial,
                    probe_serial,
                )
                serial = probe_serial

            recovered_ok, recovered_reason = _quick_shell_probe(probe_serial, probe_timeout=18, probe_interval=2)
            if recovered_ok:
                self.logger.info(
                    "Runtime recovered after ADB restart: serial=%s reason=%s",
                    probe_serial,
                    recovered_reason,
                )
                return True, recovered_reason, probe_serial

        self.logger.warning(
            "Runtime not ready after %ss serial=%s "
            "last_get_state(rc=%s,out=%s,err=%s) "
            "last_boot_completed(rc=%s,out=%s,err=%s) "
            "last_echo_ok(rc=%s,out=%s,err=%s) "
            "last_pm_path_android(rc=%s,out=%s,err=%s) "
            "last_alt_shell_id(rc=%s,out=%s,err=%s) "
            "shell_attempts=%s shell_timeouts=%s shell_success_seen=%s",
            timeout,
            serial,
            last_state["rc"],
            last_state["out"],
            last_state["err"],
            last_boot["rc"],
            last_boot["out"],
            last_boot["err"],
            last_echo["rc"],
            last_echo["out"],
            last_echo["err"],
            last_pm["rc"],
            last_pm["out"],
            last_pm["err"],
            last_alt["rc"],
            last_alt["out"],
            last_alt["err"],
            shell_attempt_count,
            shell_timeout_count,
            shell_success_seen,
        )
        if shell_dead_candidate:
            return False, "runtime_shell_unresponsive", serial
        return False, "adb_not_ready", serial

    def _run_telegram_flow(self, backend, instance_name: str, serial: Optional[str]) -> Tuple[bool, Optional[str]]:
        tg_cfg = load_telegram_config()
        serial = serial or getattr(backend, "last_started_serial", None)
        if not serial:
            try:
                devices = backend.adb.devices()
                serial = devices[0] if devices else None
            except Exception:
                serial = None
        if not serial:
            return False, "no_adb_serial"

        tg_logger = self.logger.getChild("telegram")
        ok_install = ensure_telegram_installed(
            backend=backend,
            instance_name=instance_name,
            config=tg_cfg,
            serial=serial,
            logger=tg_logger,
            launch_after=True,
            force_reinstall=True,
        )
        if not ok_install:
            return False, "telegram_install_failed"

        success, err = start_controller(adb=backend.adb, serial=serial, logger=tg_logger)
        if success:
            return True, None

        # Map common stop reasons
        if err and "5sim error" in err:
            text = err.lower()
            if "no numbers" in text or "no free phones" in text:
                return False, "no_number"
            if "balance" in text or "insufficient" in text:
                return False, "no_balance"

        return False, err or "telegram_failed"

    def _retire_runtime(self, backend, instance_name: Optional[str]) -> None:
        if not instance_name:
            return
        try:
            backend.stop(instance_name)
        except Exception:
            pass
        try:
            # wait until stopped before removing
            backend._wait_until_state(instance_name, state="stopped", timeout=20)
        except Exception:
            pass
        try:
            removed = backend._remove_instance(instance_name, timeout=15)
            if not removed:
                # second attempt with longer timeout
                removed = backend._remove_instance(instance_name, timeout=25)
        except Exception:
            removed = False
        if not removed:
            self.logger.warning("Could not remove runtime '%s' after retirement attempts.", instance_name)

    def _cleanup_runtimes(self, backend, skip_names: set[str]) -> None:
        try:
            instances = backend.list_instances()
        except Exception:
            return
        for inst in instances:
            if inst.name in skip_names:
                continue
            self.logger.info("Cleaning up stale runtime '%s'...", inst.name)
            try:
                backend.stop(inst.name)
            except Exception as exc:
                self.logger.debug("Stop stale runtime '%s' failed (continuing): %s", inst.name, exc)
            try:
                backend._wait_until_state(inst.name, state="stopped", timeout=20)
            except Exception:
                pass
            try:
                removed = backend._remove_instance(inst.name, timeout=20)
                if not removed:
                    removed = backend._remove_instance(inst.name, timeout=30)
                if not removed:
                    self.logger.warning("Could not remove stale runtime '%s'", inst.name)
            except Exception as exc:
                self.logger.debug("Remove stale runtime '%s' failed: %s", inst.name, exc)

    def _uninstall_sockstun(self, backend, serial: Optional[str]) -> None:
        if not serial:
            try:
                devices = backend.adb.devices()
                serial = devices[0] if devices else None
            except Exception:
                serial = None
        if not serial:
            return
        try:
            cfg = load_sockstun_config()
            pkg = cfg.package or "hev.sockstun"
            backend.adb.shell(f"pm uninstall {pkg}", device=serial)
        except Exception:
            pass

    def _persist_proxy_to_account(self, proxy_line: str) -> None:
        try:
            from app.features.fivesim.storage import load_current_account_record, update_account_record
        except Exception:
            return
        record = load_current_account_record() or {}
        phone_key = record.get("phone_key")
        if not phone_key:
            return
        parsed = self._parse_proxy_line(proxy_line)
        update_account_record(phone_key, {"proxy": parsed})

    def _parse_proxy_line(self, proxy_line: str) -> dict:
        parts = proxy_line.split(":")
        host = parts[0] if len(parts) > 0 else None
        port = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
        user = parts[2] if len(parts) > 2 else None
        pwd = parts[3] if len(parts) > 3 else None
        return {
            "raw": proxy_line,
            "host": host,
            "port": port,
            "username": user,
            "password": pwd,
        }

    def _persist_proxy_verification_state(
        self,
        *,
        runtime_name: Optional[str],
        verified_ip: Optional[str],
        host_ip: Optional[str],
        proxy_line: Optional[str],
    ) -> None:
        if not runtime_name:
            return
        try:
            browser_logger = self.logger.getChild("browser")
            data = load_browser_state(runtime_name, logger=browser_logger)
            browser_block = data.setdefault("browser", {})
            proxy_state = browser_block.setdefault("proxy_verification", {})
            proxy_state["proxy_verified"] = True
            proxy_state["verified_ip"] = verified_ip
            proxy_state["host_ip"] = host_ip
            proxy_state["verified_at"] = datetime.now(timezone.utc).isoformat()
            proxy_state["proxy_line"] = proxy_line
            save_browser_state(runtime_name, data, logger=browser_logger)
            self.logger.info(
                "Proxy verification metadata persisted runtime=%s verified_ip=%s host_ip=%s",
                runtime_name,
                verified_ip,
                host_ip,
            )
        except Exception as exc:
            self.logger.warning("Failed to persist proxy verification metadata runtime=%s error=%s", runtime_name, exc)

    def _launch_sockstun(self, instance_name: str, backend, config, serial: Optional[str]) -> None:
        pkg = config.package
        serial = serial or getattr(backend, "last_started_serial", None)

        if serial:
            try:
                backend.adb.shell(
                    f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1", device=serial
                )
                return
            except Exception as exc:
                self.logger.warning("Sockstun ADB launch failed: %s", exc)

        ok, msg = backend.run_app_via_console(instance_name, pkg)
        self.logger.info("Sockstun ldconsole runapp: ok=%s msg=%s", ok, msg)

    # Outcome helpers ----------------------------------------------------
    def _handle_telegram_success(self, backend, runtime_name: Optional[str], serial: Optional[str]) -> CycleResult:
        """
        After Telegram login, attempt my.telegram, then session build based on session_type.
        """
        phone_key = self._current_phone_key()
        mytg_logger = self.logger.getChild("my_telegram")
        mytg_ok = start_my_telegram_flow(
            backend=backend,
            instance_name=runtime_name,
            adb=backend.adb if backend else None,
            serial=serial,
            logger=mytg_logger,
        )

        session_type = self._current_session_type()
        session_ok = False
        session_string = None
        session_reason = None

        from app.features.fivesim.storage import update_account_record

        record = None
        api_id = None
        api_hash = None
        configured = False
        try:
            from app.features.fivesim.storage import load_current_account_record
            record = load_current_account_record() or {}
            mt_block = record.get("my_telegram") or {}
            api_id = mt_block.get("api_id")
            api_hash = mt_block.get("api_hash")
            configured = bool(api_id and api_hash)
        except Exception:
            configured = False

        if mytg_ok and configured and session_type == "pyrogram":
            sess_logger = self.logger.getChild("session.pyrogram")
            session_ok, session_string, session_reason = build_session(
                session_type="pyrogram",
                logger=sess_logger,
                return_string=True,
                adb=backend.adb if backend else None,
                serial=serial,
                backend=backend,
            )

        if phone_key:
            if mytg_ok:
                if not configured:
                    update_account_record(
                        phone_key,
                        {
                            "state": "MYTG_API_FORM_PENDING",
                            "preserve": True,
                            "runtime_name": runtime_name,
                            "partial_reason": "mytelegram_api_missing",
                            "rescue_needed": True,
                            "final_status": None,
                            "telegram": {"logged_in": True},
                            "my_telegram": {"configured": False},
                        },
                    )
                elif session_ok and session_string:
                    update_account_record(
                        phone_key,
                        {
                            "state": "COMPLETE",
                            "final_status": "COMPLETE",
                            "preserve": True,
                            "runtime_name": runtime_name,
                            "partial_reason": None,
                            "rescue_needed": False,
                            "telegram": {"logged_in": True},
                            "my_telegram": {"configured": True},
                        },
                    )
                else:
                    update_account_record(
                        phone_key,
                        {
                            "state": "SESSION_PENDING",
                            "preserve": True,
                            "runtime_name": runtime_name,
                            "partial_reason": session_reason or "session_not_generated",
                            "rescue_needed": True,
                            "final_status": None,
                            "telegram": {"logged_in": True},
                            "my_telegram": {"configured": True},
                        },
                    )
            else:
                update_account_record(
                    phone_key,
                    {
                        "state": "MYTG_PENDING",
                        "preserve": True,
                        "runtime_name": runtime_name,
                        "partial_reason": "mytelegram_not_completed",
                        "rescue_needed": True,
                        "final_status": None,
                        "telegram": {"logged_in": True},
                        "my_telegram": {"configured": False},
                    },
                )

        if mytg_ok and configured and session_ok and session_string:
            return CycleResult(
                status="success",
                reason="pyrogram_session_complete",
                attempts=0,
                failures=0,
                hard_reset_used=False,
                runtime_instance=runtime_name,
                serial=serial,
                account_state="COMPLETE",
                partial_reason=None,
                phone_key=phone_key,
                preserve_runtime=True,
                tg_logged_in=True,
                session_ready=True,
                mytelegram_ready=True,
            )

        if mytg_ok and not configured:
            reason = "telegram_ok_mytg_pending:mytelegram_api_missing"
            account_state = "MYTG_API_FORM_PENDING"
            partial_reason = "mytelegram_api_missing"
        elif mytg_ok:
            reason = "telegram_ok_session_pending" if not session_reason else f"telegram_ok_session_pending:{session_reason}"
            account_state = "SESSION_PENDING"
            partial_reason = (session_reason or "session_not_generated")
        else:
            reason = "telegram_ok_mytg_pending"
            account_state = "MYTG_PENDING"
            partial_reason = "mytelegram_not_completed"

        return CycleResult(
            status="partial",
            reason=reason,
            attempts=0,
            failures=0,
            hard_reset_used=False,
            runtime_instance=runtime_name,
            serial=serial,
            account_state=account_state,
            partial_reason=partial_reason,
            phone_key=phone_key,
            preserve_runtime=True,
            tg_logged_in=True,
            session_ready=False,
            mytelegram_ready=mytg_ok,
        )

    def _current_phone_key(self) -> Optional[str]:
        try:
            from app.features.fivesim.storage import load_current_account_record
        except Exception:
            return None
        record = load_current_account_record() or {}
        return record.get("phone_key")

    def _current_session_type(self) -> str:
        try:
            from app.features.fivesim.storage import load_current_account_record
        except Exception:
            return "pyrogram"
        record = load_current_account_record() or {}
        return record.get("session_type") or "pyrogram"

    def _record_cycle_outcome(self, result: CycleResult) -> None:
        """Update job counters/status based on a completed cycle."""
        job = self.job_service.get_current_job() if hasattr(self.job_service, "get_current_job") else None
        if not job:
            return

        # Stop reasons update job status
        if result.stop_reason:
            self.job_service.update_job(job.id, status="stopped", stop_reason=result.stop_reason)

        # Counters
        if result.status == "success":
            self.job_service.update_job(
                job.id,
                completed_count=job.completed_count + 1,
                partial_count=job.partial_count,
                failed_count=job.failed_count,
            )
        elif result.status == "partial":
            self.job_service.update_job(
                job.id,
                completed_count=job.completed_count,
                partial_count=job.partial_count + 1,
                failed_count=job.failed_count,
            )
        elif result.status == "failed":
            self.job_service.update_job(
                job.id,
                completed_count=job.completed_count,
                partial_count=job.partial_count,
                failed_count=job.failed_count + 1,
            )

    def _collect_preserved_runtime_names(self) -> set[str]:
        """Scan account files for preserved runtimes to skip cleanup."""
        names: set[str] = set()
        try:
            from pathlib import Path
            import json

            base = Path("data/accounts/active")
            if not base.exists():
                return names
            for path in base.glob("*.json"):
                try:
                    data = json.loads(path.read_text(encoding="utf-8") or "{}")
                except Exception:
                    continue
                if not data.get("preserve"):
                    continue
                runtime_name = data.get("runtime_name")
                if runtime_name:
                    names.add(runtime_name)
        except Exception:
            return names
        return names

    def _mark_account_failed(self, reason: str) -> None:
        phone_key = self._current_phone_key()
        if not phone_key:
            return
        try:
            from app.features.fivesim.storage import update_account_record
        except Exception:
            return
        update_account_record(
            phone_key,
            {"state": "FAILED", "failure": {"has_failed": True, "step": reason, "reason": reason}, "preserve": False},
        )
