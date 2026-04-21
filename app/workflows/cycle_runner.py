from __future__ import annotations

import time
import random
import subprocess
from datetime import datetime, timezone
from dataclasses import dataclass
from typing import Optional, Dict, Any, Tuple

from app.features.telegram import (
    ensure_telegram_installed,
    load_telegram_config,
)
from app.features.telegram.flow.controller import start_controller
from app.features.telegram.flow.foreground import _ensure_telegram_foreground
from app.features.telegram.actions.clear_chats import clear_all_telegram_chats
from app.features.browser.actions.state_store import load_browser_state, save_browser_state
from app.features.sockstun import ensure_sockstun_installed, load_sockstun_config
from app.features.sockstun.set_proxy import set_proxy as set_sockstun_proxy
from app.features.sockstun.verify_ip import verify_ip
from app.features.telegram import check_proxy_ip_allowed
from app.features.my_telegram_local_browser.controller import (
    run_proxied_mytelegram_debug_flow,
    run_proxied_mytelegram_full_flow,
)
from app.features.session.controller import build_session
from app.core.config import (
    DEFAULT_MAX_ATTEMPTS_PER_TARGET,
    MAX_MAX_ATTEMPTS_PER_TARGET,
    MIN_MAX_ATTEMPTS_PER_TARGET,
)

MYTG_DEBUG_FALLBACK_REASONS = {
    "app_title_field_missing",
    "app_short_name_field_missing",
    "app_url_field_missing",
    "app_description_field_missing",
    "app_creation_field_value_not_applied",
    "duplicate_short_name",
    "invalid_short_name",
    "url_invalid",
    "url_required",
    "description_required",
    "description_invalid",
    "title_required",
    "title_invalid",
    "platform_required",
    "field_validation_error",
    "app_creation_validation_unknown",
    "api_credentials_not_found",
    "create_application_button_missing",
    "app_creation_form_stuck",
    "app_creation_submit_no_navigation",
    "app_creation_submit_same_form_no_validation",
    "app_creation_submit_button_disabled",
    "app_creation_submit_platform_not_applied",
    "app_creation_server_generic_error",
    "api_create_failed",
}

MYTG_DEBUG_FALLBACK_COOLDOWN_REASONS = {
    "app_creation_server_generic_error",
    "app_creation_validation_unknown_with_payload",
}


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


HARD_STOP_REASONS = {
    "no_proxies",
    "no_number",
    "no_balance",
}

INSTALL_POPUP_RUNTIME_POISON_REASONS = {
    "install_popup_file_occupied",
    "ldplayer_install_popup_failed",
    "apk_file_locked",
}

PARKED_DEFERRED_STATES = {"MYTG_PENDING", "MYTG_API_FORM_PENDING", "SESSION_PENDING"}
WORKFLOW_STATE_NEW = "NEW"
WORKFLOW_STATE_STAGE1_READY = "STAGE1_READY"
WORKFLOW_STATE_STAGE2_PENDING = "STAGE2_PENDING"
WORKFLOW_STATE_STAGE3_PENDING = "STAGE3_PENDING"
WORKFLOW_STATE_COMPLETE = "COMPLETE"
WORKFLOW_STATE_FAILED_HARD = "FAILED_HARD"


class CycleRunner:
    """Coordinates the full Telegram onboarding workflow with retries and one hard reset."""

    def __init__(
        self,
        job_service,
        device_manager,
        proxy_manager,
        logger,
        template_name: str,
        max_attempts_per_target: int = DEFAULT_MAX_ATTEMPTS_PER_TARGET,
    ):
        self.job_service = job_service
        self.device_manager = device_manager
        self.proxy_manager = proxy_manager
        self.logger = logger
        self.template_name = template_name or "LDPlayer_template"
        self.default_max_attempts_per_target = self._normalize_max_attempts_per_target(max_attempts_per_target)

    def set_max_attempts_per_target(self, value: int) -> None:
        self.default_max_attempts_per_target = self._normalize_max_attempts_per_target(value)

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
        reserved_runtime_owners = self._collect_reserved_runtime_owners()
        reserved_runtime_names = set(reserved_runtime_owners.keys())
        for reserved_runtime_name, owner_phone_key in sorted(reserved_runtime_owners.items()):
            self.logger.info(
                "runtime_reserved_for_deferred_account phone_key=%s runtime_name=%s",
                owner_phone_key,
                reserved_runtime_name,
            )
        skip = {self.template_name, *reserved_runtime_names}
        self._cleanup_runtimes(backend, skip_names=skip)

        attempts = 0
        failures = 0
        hard_reset_used = False
        max_attempts_per_target = self._resolve_job_max_attempts_per_target()
        hard_reset_threshold = 3
        post_reset_failure_limit = max(1, max_attempts_per_target - hard_reset_threshold)
        runtime_name = None
        serial = None
        last_proxy_line = None
        self.logger.info(
            "cycle_attempt_policy max_attempts_per_target=%s hard_reset_threshold=%s post_reset_failure_limit=%s",
            max_attempts_per_target,
            hard_reset_threshold,
            post_reset_failure_limit,
        )

        while True:
            if attempts >= max_attempts_per_target:
                self.logger.warning(
                    "max_attempts_per_target_reached attempts=%s cap=%s failures=%s hard_reset_used=%s",
                    attempts,
                    max_attempts_per_target,
                    failures,
                    hard_reset_used,
                )
                result = CycleResult(
                    status="failed",
                    reason="retries_exhausted_after_hard_reset",
                    attempts=attempts,
                    failures=failures,
                    hard_reset_used=hard_reset_used,
                    runtime_instance=runtime_name,
                    serial=serial,
                    stop_reason="retries_exhausted_after_hard_reset",
                )
                self._record_cycle_outcome(result)
                return result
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
                owner_phone_key = reserved_runtime_owners.get(runtime_name)
                if owner_phone_key:
                    self.logger.warning(
                        "runtime_skip_reserved_for_parked_account runtime_name=%s owner_phone_key=%s",
                        runtime_name,
                        owner_phone_key,
                    )
                    runtime_name = None
                    serial = None
                    continue
                if reserved_runtime_names:
                    previous_reserved_runtime = sorted(reserved_runtime_names)[0]
                    self.logger.info(
                        "runtime_allocated_for_next_target runtime_name=%s previous_reserved_runtime=%s",
                        runtime_name,
                        previous_reserved_runtime,
                    )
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
                if stop_reason in INSTALL_POPUP_RUNTIME_POISON_REASONS:
                    failures += 1
                    self.logger.warning(
                        "install_popup_runtime_retire reason=%s runtime=%s app=sockstun",
                        stop_reason,
                        current_runtime,
                    )
                    self._retire_runtime(backend, current_runtime)
                    runtime_name = None
                    serial = None
                    self.logger.info("install_popup_retry_fresh_clone")
                    continue
                # Treat ip_verify_failed and proxy_consumed as recoverable; no_proxies is terminal.
                if stop_reason == "no_proxies":
                    self.logger.warning("proxy_stage_terminal_no_proxies")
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
                    self.logger.warning("Proxy setup failed (%s); resetting apps and retrying...", stop_reason)
                    self.logger.info("app_reset_after_proxy_failure")
                    self._reset_apps_after_failed_attempt(backend, serial)
                    self.logger.info("app_reset_after_proxy_failure_done")
                    failures += 1
                    remaining_proxies = self._count_remaining_proxies()
                    self.logger.info("proxy_list_remaining_count=%s", remaining_proxies)
                    if remaining_proxies <= 0:
                        self.logger.warning("proxy_stage_terminal_no_proxies")
                        print("No proxies left in proxy-list.txt. Please add more proxies.")
                        result = CycleResult(
                            status="failed",
                            reason="no_proxies",
                            attempts=attempts,
                            failures=failures,
                            hard_reset_used=hard_reset_used,
                            runtime_instance=runtime_name,
                            serial=serial,
                            stop_reason="no_proxies",
                        )
                        self._record_cycle_outcome(result)
                        return result
                    if hard_reset_used and failures >= post_reset_failure_limit:
                        self.logger.warning(
                            "proxy_failure_but_proxies_remain continuing reason=%s failure_count=%s threshold=%s",
                            stop_reason,
                            failures,
                            post_reset_failure_limit,
                        )
                        self.logger.info("proxy_stage_not_stopping_job")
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

            # 4) Telegram flow
            tg_ok, tg_reason = self._run_telegram_flow(backend, runtime_name, serial)
            if tg_ok:
                if last_proxy_line:
                    self._persist_proxy_to_account(last_proxy_line)
                result = self._finalize_telegram_phase_deferred_split(
                    backend=backend,
                    runtime_name=runtime_name,
                    serial=serial,
                )
                result.attempts = attempts
                result.failures = failures
                result.hard_reset_used = hard_reset_used
                result.runtime_instance = runtime_name
                result.serial = serial
                self._record_cycle_outcome(result)
                return result

            failures += 1
            self.logger.info("Telegram flow failed (reason=%s). failure_count=%s", tg_reason, failures)

            if not tg_reason:
                self.logger.warning("telegram returned empty reason; normalizing to unknown_telegram_failure")
                tg_reason = "unknown_telegram_failure"

            if tg_reason in INSTALL_POPUP_RUNTIME_POISON_REASONS:
                self.logger.warning(
                    "install_popup_runtime_retire reason=%s runtime=%s app=telegram",
                    tg_reason,
                    current_runtime,
                )
                self._retire_runtime(backend, current_runtime)
                runtime_name = None
                serial = None
                self.logger.info("install_popup_retry_fresh_clone")
                continue

            # HARD STOP REASONS (DO NOT RETRY)
            if tg_reason in HARD_STOP_REASONS:
                self.logger.warning("Hard stop triggered: %s", tg_reason)
                self.logger.info("telegram_hard_fail_exit reason=%s", tg_reason)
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

            self.logger.warning("telegram_stage_retryable_failure reason=%s", tg_reason)

            self.logger.info("app_reset_after_telegram_failure")
            self._reset_apps_after_failed_attempt(backend, serial)
            self.logger.info("app_reset_after_telegram_failure_done")

            if failures >= hard_reset_threshold and not hard_reset_used:
                self.logger.warning(
                    "telegram_stage_hard_reset_triggered reason=%s failure_count=%s threshold=%s",
                    tg_reason,
                    failures,
                    hard_reset_threshold,
                )
                self.logger.info(
                    "Reached %s failures; performing one-time hard reset (clone fresh runtime).",
                    hard_reset_threshold,
                )
                self._retire_runtime(backend, current_runtime)
                runtime_name = None
                serial = None
                hard_reset_used = True
                failures = 0
                continue

            if hard_reset_used and failures >= post_reset_failure_limit:
                result = CycleResult(
                    status="failed",
                    reason="retries_exhausted_after_hard_reset",
                    attempts=attempts,
                    failures=failures,
                    hard_reset_used=hard_reset_used,
                    runtime_instance=runtime_name,
                    serial=serial,
                    stop_reason="retries_exhausted_after_hard_reset",
                )
                self._record_cycle_outcome(result)
                return result

            # Retry loop (keep current runtime; lower layers already cleaned apps/proxy line)
            self.logger.info("Retrying workflow (failure_count=%s, hard_reset_used=%s)", failures, hard_reset_used)

    def _normalize_max_attempts_per_target(self, value: int) -> int:
        try:
            parsed = int(value)
        except Exception:
            parsed = int(DEFAULT_MAX_ATTEMPTS_PER_TARGET)
        if parsed < MIN_MAX_ATTEMPTS_PER_TARGET:
            return int(MIN_MAX_ATTEMPTS_PER_TARGET)
        if parsed > MAX_MAX_ATTEMPTS_PER_TARGET:
            return int(MAX_MAX_ATTEMPTS_PER_TARGET)
        return parsed

    def _resolve_job_max_attempts_per_target(self) -> int:
        default_value = self._normalize_max_attempts_per_target(self.default_max_attempts_per_target)
        job = self.job_service.get_current_job() if hasattr(self.job_service, "get_current_job") else None
        if not job:
            self.logger.info("cycle_attempt_policy_source=default max_attempts_per_target=%s", default_value)
            return default_value
        raw_value = getattr(job, "max_attempts", default_value)
        resolved = self._normalize_max_attempts_per_target(raw_value)
        self.logger.info(
            "cycle_attempt_policy_source=job job_id=%s max_attempts_per_target=%s",
            str(getattr(job, "id", "") or "-"),
            resolved,
        )
        return resolved

    # Internal helpers ----------------------------------------------------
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
        ok, install_reason = ensure_sockstun_installed(
            backend=backend,
            instance_name=instance_name,
            config=sockstun_cfg,
            serial=serial,
            logger=self.logger.getChild("sockstun"),
            return_reason=True,
        )
        if not ok:
            if install_reason in INSTALL_POPUP_RUNTIME_POISON_REASONS:
                self.logger.warning("install_popup_detected app=sockstun reason=%s", install_reason)
                return False, install_reason, None
            return False, "sockstun_install_failed", None

        self._launch_sockstun(instance_name, backend, sockstun_cfg, serial)
        time.sleep(3.0)  # allow UI to settle before tapping proxy fields

        sock_logger = self.logger.getChild("sockstun")

        proxy_line_used: Optional[str] = None

        # Check whether proxy file has at least one non-empty line.
        def _has_any_proxy() -> bool:
            if not proxy_list_path.exists():
                return False
            for line in proxy_list_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    return True
            return False

        if not _has_any_proxy():
            return False, "no_proxies", None

        final_reason = "proxy_failed"
        last_verify_ip = None
        last_check_reason = None
        last_host_ip = None

        for attempt in (1, 2):
            proxy_select_reason = None
            try:
                proxy_ok, proxy_line, proxy_select_reason = set_sockstun_proxy(
                    serial=serial,
                    adb=backend.adb,
                    config=sockstun_cfg,
                    logger=sock_logger,
                    return_reason=True,
                )
                if proxy_line:
                    proxy_line_used = proxy_line
            except Exception as exc:
                sock_logger.error("Proxy set failed (attempt %s): %s", attempt, exc)
                proxy_ok = False
            if (not proxy_ok) and proxy_select_reason in {
                "unmapped_fivesim_country",
                "no_matching_country_socks5_proxy",
            }:
                sock_logger.warning("%s", proxy_select_reason)
                return False, proxy_select_reason, None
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
                final_reason = proxy_select_reason or "proxy_failed"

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

    def _count_remaining_proxies(self) -> int:
        try:
            cfg = load_sockstun_config()
            path = cfg.proxy_list_path
            if not path.exists():
                return 0
            return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
        except Exception:
            return 0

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
            self.logger.info("runtime_recovery_bound_serial=%s", serial)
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
                seen_serial = ",".join(devices_after)
                self.logger.warning(
                    "runtime_recovery_refused_serial_switch expected=%s seen=%s",
                    serial,
                    seen_serial,
                )

            recovered_ok, recovered_reason = _quick_shell_probe(probe_serial, probe_timeout=18, probe_interval=2)
            if recovered_ok:
                self.logger.info(
                    "Runtime recovered after ADB restart: serial=%s reason=%s",
                    probe_serial,
                    recovered_reason,
                )
                return True, recovered_reason, probe_serial
            self.logger.warning("runtime_recovery_failed_original_serial serial=%s", serial)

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
        ok_install, install_reason = ensure_telegram_installed(
            backend=backend,
            instance_name=instance_name,
            config=tg_cfg,
            serial=serial,
            logger=tg_logger,
            launch_after=True,
            force_reinstall=True,
            return_reason=True,
        )
        if not ok_install:
            if install_reason in INSTALL_POPUP_RUNTIME_POISON_REASONS:
                tg_logger.warning("install_popup_detected app=telegram reason=%s", install_reason)
                return False, install_reason
            return False, "telegram_install_failed"

        tg_logger.info("telegram_full_flow_start")
        success, err = start_controller(adb=backend.adb, serial=serial, logger=tg_logger)
        if success:
            tg_logger.info("telegram_full_flow_success")
            return True, None

        # Map common stop reasons
        if err and "5sim error" in err:
            text = err.lower()
            if (
                "no numbers" in text
                or "no free phones" in text
                or "no_number_within_price_limit" in text
                or "no_price_data" in text
                or "buy_failed_within_price_limit" in text
            ):
                tg_logger.warning("telegram_full_flow_failed reason=no_number")
                return False, "no_number"
            if "balance" in text or "insufficient" in text:
                tg_logger.warning("telegram_full_flow_failed reason=no_balance")
                return False, "no_balance"

        fail_reason = err or "telegram_failed"
        tg_logger.warning("telegram_full_flow_failed reason=%s", fail_reason)
        return False, fail_reason

    def _finalize_telegram_phase_deferred_split(
        self,
        *,
        backend,
        runtime_name: Optional[str],
        serial: Optional[str],
    ) -> CycleResult:
        self.logger.info("telegram_phase_finalize_start")
        self.logger.info("mytelegram_auto_launch_skipped_deferred_split")
        self.logger.info("phase1_deferred_skip_stages mytelegram_auto_launch=false session_build=false")

        phone_key = self._current_phone_key()
        from app.features.fivesim.storage import update_account_record

        if phone_key:
            update_account_record(
                phone_key,
                {
                    "state": "MYTG_PENDING",
                    "workflow_state": WORKFLOW_STATE_STAGE1_READY,
                    "preserve": True,
                    "runtime_name": runtime_name,
                    "telegram": {"logged_in": True},
                    "final_status": None,
                    "partial_reason": "telegram_ready_mytg_deferred",
                    "rescue_needed": False,
                },
            )
            if runtime_name:
                self.logger.info(
                    "runtime_reserved_for_deferred_account phone_key=%s runtime_name=%s",
                    phone_key,
                    runtime_name,
                )
            self.logger.info(
                "record_stage1_complete_parked_for_later phone_key=%s state=%s",
                phone_key,
                WORKFLOW_STATE_STAGE1_READY,
            )
            self._release_runtime_after_partial(
                backend=backend,
                phone_key=phone_key,
                runtime_name=runtime_name,
            )
            self.logger.info(
                "parked_partial_available_for_resume phone_key=%s state=%s",
                phone_key,
                WORKFLOW_STATE_STAGE1_READY,
            )
            self.logger.info("telegram_phase_complete_mytg_deferred")
        else:
            self.logger.warning("telegram_phase_complete_mytg_deferred phone_key_missing=true")

        self.logger.info(
            "phase1_deferred_result state=MYTG_PENDING partial_reason=telegram_ready_mytg_deferred preserve_runtime=true"
        )
        return CycleResult(
            status="partial",
            reason="stage1_ready_parked_for_later",
            attempts=0,
            failures=0,
            hard_reset_used=False,
            runtime_instance=runtime_name,
            serial=serial,
            account_state="MYTG_PENDING",
            partial_reason="telegram_ready_mytg_deferred",
            phone_key=phone_key,
            preserve_runtime=True,
            tg_logged_in=True,
            session_ready=False,
            mytelegram_ready=False,
            stop_reason=None,
        )

    def _release_runtime_after_partial(self, *, backend, phone_key: Optional[str], runtime_name: Optional[str]) -> None:
        runtime = str(runtime_name or "").strip()
        if not runtime:
            return
        try:
            backend.stop(runtime)
        except Exception as exc:
            self.logger.debug("runtime_release_stop_failed runtime_name=%s error=%s", runtime, exc)
        try:
            backend._wait_until_state(runtime, state="stopped", timeout=20)
        except Exception:
            pass
        self.logger.info(
            "runtime_released_after_partial phone_key=%s runtime_name=%s",
            phone_key or "unknown",
            runtime,
        )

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

    def _uninstall_telegram(self, backend, serial: Optional[str]) -> None:
        if not serial:
            try:
                devices = backend.adb.devices()
                serial = devices[0] if devices else None
            except Exception:
                serial = None
        if not serial:
            return
        try:
            cfg = load_telegram_config()
            candidates = [
                cfg.package or "org.telegram.messenger",
                "org.telegram.messenger",
                "org.telegram.messenger.web",
            ]
            seen = set()
            for pkg in candidates:
                if not pkg or pkg in seen:
                    continue
                seen.add(pkg)
                try:
                    backend.adb.shell(f"pm uninstall {pkg}", device=serial)
                except Exception:
                    pass
        except Exception:
            pass

    def _reset_apps_after_failed_attempt(self, backend, serial: Optional[str]) -> None:
        self._uninstall_sockstun(backend, serial)
        self._uninstall_telegram(backend, serial)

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
    def _prepare_telegram_for_mytelegram_code_fetch(
        self,
        *,
        backend,
        runtime_name: Optional[str],
        serial: Optional[str],
    ) -> bool:
        self.logger.info("telegram_premytelegram_cleanup_start")
        if not backend or not getattr(backend, "adb", None) or not serial:
            self.logger.warning("telegram_premytelegram_cleanup_foreground_failed reason=no_backend_or_serial")
            self.logger.info("telegram_premytelegram_cleanup_done")
            return False

        adb = backend.adb
        package = (load_telegram_config().package or "org.telegram.messenger").strip()
        logger = self.logger.getChild("telegram")

        foreground_ok = _ensure_telegram_foreground(
            adb=adb,
            serial=serial,
            logger=logger,
            backend=backend,
            instance_name=runtime_name,
            package=package,
        )
        if foreground_ok:
            self.logger.info("telegram_premytelegram_foreground_ok")
        else:
            self.logger.warning("telegram_premytelegram_cleanup_foreground_failed reason=initial_foreground_not_confirmed")

        time.sleep(2.5)

        dismiss_taps = [
            ("continue", "input tap 850 1430"),
            ("allow_1", "input tap 820 1100"),
            ("allow_2", "input tap 820 1100"),
        ]
        for name, command in dismiss_taps:
            try:
                adb.shell(command, device=serial, timeout=5)
                self.logger.info("telegram_premytelegram_popup_dismiss_attempt name=%s", name)
            except Exception as exc:
                self.logger.debug("telegram_premytelegram_popup_dismiss_failed name=%s error=%s", name, exc)
            time.sleep(0.5)

        final_foreground_ok = _ensure_telegram_foreground(
            adb=adb,
            serial=serial,
            logger=logger,
            backend=backend,
            instance_name=runtime_name,
            package=package,
        )
        if final_foreground_ok:
            self.logger.info("telegram_premytelegram_foreground_ok")
        else:
            self.logger.warning("telegram_premytelegram_cleanup_foreground_failed reason=final_foreground_not_confirmed")

        self.logger.info("telegram_premytelegram_cleanup_done")
        return final_foreground_ok

    def _handle_telegram_success(self, backend, runtime_name: Optional[str], serial: Optional[str]) -> CycleResult:
        """
        Legacy Phase-0/Phase-2 path.
        Phase 1 deferred split does not call this from run_workflow().

        After Telegram login, run proxied HTTP my.telegram flow,
        then session build based on session_type.
        """
        self.logger.info("legacy_path_handle_telegram_success_invoked not_used_in_phase1_deferred_split")
        phone_key = self._current_phone_key()
        local_logger = self.logger.getChild("my_telegram.proxied_browser")
        selected_headless_proxy_line: Optional[str] = None

        def _capture_headless_proxy(proxy_line: str) -> None:
            nonlocal selected_headless_proxy_line
            line = str(proxy_line or "").strip()
            if not line:
                return
            selected_headless_proxy_line = line
            host, port = line.split(":", 2)[:2] if ":" in line else (line, "")
            self.logger.info(
                "main_flow_proxy_selected_for_headless host=%s port=%s",
                host or "unknown",
                port or "unknown",
            )

        self.logger.info("Switching to proxied HTTP my.telegram flow")
        self._prepare_telegram_for_mytelegram_code_fetch(
            backend=backend,
            runtime_name=runtime_name,
            serial=serial,
        )
        headless_ok, headless_reason = run_proxied_mytelegram_full_flow(
            backend=backend,
            instance_name=runtime_name,
            adb=backend.adb if backend else None,
            serial=serial,
            logger=local_logger,
            headless=True,
            on_proxy_selected=_capture_headless_proxy,
        )
        self.logger.info("mytelegram_headless_result ok=%s reason=%s", headless_ok, headless_reason or "none")
        if headless_ok:
            self.logger.info("Proxied HTTP browser flow success")
        else:
            self.logger.warning("Proxied HTTP browser flow failed: reason=%s", headless_reason)

        mytg_attempt_ok = bool(headless_ok)
        mytg_reason = headless_reason
        debug_attempted = False
        debug_ok_result: Optional[bool] = None
        debug_reason_result: Optional[str] = None

        readiness = self._current_mytelegram_readiness()
        configured = bool(readiness.get("configured"))
        api_id_present = bool(readiness.get("api_id_present"))
        api_hash_present = bool(readiness.get("api_hash_present"))
        creation_status = readiness.get("creation_status")
        creation_reason = readiness.get("creation_reason")
        self.logger.info(
            "mytelegram_account_readiness configured=%s api_id_present=%s api_hash_present=%s creation_status=%s creation_reason=%s",
            configured,
            api_id_present,
            api_hash_present,
            creation_status or "none",
            creation_reason or "none",
        )

        if configured:
            self.logger.info("mytelegram_already_configured_skip_debug")
            if not headless_ok:
                self.logger.info("mytelegram_headless_failed_but_credentials_present_continue")
        elif headless_ok:
            self.logger.info("mytelegram_headless_success_but_credentials_missing_preserve_partial")
        else:
            if headless_reason == "app_creation_server_generic_error":
                cooldown_info = self._current_mytelegram_cooldown()
                cooldown_until = str(cooldown_info.get("next_allowed_mytg_attempt_at") or "").strip()
                self.logger.warning("mytelegram_server_block_detected reason=%s", headless_reason or "unknown")
                self.logger.info("mytelegram_server_block_no_retry_same_cycle")
                if cooldown_until:
                    self.logger.info("mytelegram_server_block_cooldown_set_until=%s", cooldown_until)
                self.logger.info("mytelegram_debug_fallback_skipped reason=server_block")
            elif headless_reason == "mytelegram_cooldown_active":
                cooldown_info = self._current_mytelegram_cooldown()
                cooldown_until = str(cooldown_info.get("next_allowed_mytg_attempt_at") or "").strip()
                self.logger.info("mytelegram_server_block_no_retry_same_cycle")
                if cooldown_until:
                    self.logger.info("mytelegram_server_block_cooldown_set_until=%s", cooldown_until)
                self.logger.info("mytelegram_debug_fallback_skipped reason=server_block")
            elif headless_reason == "mytelegram_rate_limited":
                self.logger.info("mytelegram_rate_limited_credentials_missing_preserve_partial")
                self.logger.info("mytelegram_debug_fallback_skipped reason=%s", headless_reason or "unknown")
            elif self._is_mytg_debug_fallback_reason(headless_reason):
                debug_attempted = True
                if self._is_mytg_debug_fallback_cooldown_reason(headless_reason):
                    wait_seconds = random.randint(180, 420)
                    self.logger.info(
                        "mytelegram_debug_fallback_cooldown_start reason=%s wait_seconds=%s",
                        headless_reason or "unknown",
                        wait_seconds,
                    )
                    self._log_debug_fallback_wait(reason=headless_reason, wait_seconds=wait_seconds)
                    self.logger.info(
                        "mytelegram_debug_fallback_cooldown_done reason=%s",
                        headless_reason or "unknown",
                    )
                self.logger.info("mytelegram_debug_fallback_start reason=%s", headless_reason or "unknown")
                debug_ok = False
                debug_reason: str | None = "same_proxy_unavailable"
                if selected_headless_proxy_line:
                    host, port = selected_headless_proxy_line.split(":", 2)[:2] if ":" in selected_headless_proxy_line else (selected_headless_proxy_line, "")
                    self.logger.info("main_flow_same_proxy_fallback_enabled")
                    self.logger.info(
                        "main_flow_proxy_reuse_for_debug_fallback host=%s port=%s",
                        host or "unknown",
                        port or "unknown",
                    )
                    debug_ok, debug_reason = run_proxied_mytelegram_debug_flow(
                        backend=backend,
                        instance_name=runtime_name,
                        adb=backend.adb if backend else None,
                        serial=serial,
                        logger=local_logger,
                        preferred_proxy_line=selected_headless_proxy_line,
                    )
                else:
                    self.logger.warning("main_flow_same_proxy_fallback_unavailable reason=headless_proxy_not_captured")
                    self.logger.info("mytelegram_debug_fallback_skipped reason=same_proxy_unavailable")
                self.logger.info("mytelegram_debug_fallback_result ok=%s reason=%s", debug_ok, debug_reason or "none")
                debug_ok_result = bool(debug_ok)
                debug_reason_result = debug_reason
                mytg_attempt_ok = mytg_attempt_ok or bool(debug_ok)
                if debug_reason:
                    mytg_reason = debug_reason

                readiness = self._current_mytelegram_readiness()
                configured = bool(readiness.get("configured"))
                api_id_present = bool(readiness.get("api_id_present"))
                api_hash_present = bool(readiness.get("api_hash_present"))
                creation_status = readiness.get("creation_status")
                creation_reason = readiness.get("creation_reason")
                self.logger.info(
                    "mytelegram_account_readiness configured=%s api_id_present=%s api_hash_present=%s creation_status=%s creation_reason=%s",
                    configured,
                    api_id_present,
                    api_hash_present,
                    creation_status or "none",
                    creation_reason or "none",
                )
                if configured:
                    self.logger.info("mytelegram_debug_fallback_succeeded_continue")
                else:
                    self.logger.info("mytelegram_debug_fallback_skipped reason=credentials_missing_after_debug")
            else:
                self.logger.info("mytelegram_debug_fallback_skipped reason=%s", headless_reason or "unknown")

        self.logger.info(
            "main_flow_mytg_phase_summary headless_ok=%s headless_reason=%s debug_attempted=%s debug_ok=%s debug_reason=%s configured=%s api_id_present=%s api_hash_present=%s creation_status=%s creation_reason=%s",
            bool(headless_ok),
            headless_reason or "none",
            debug_attempted,
            debug_ok_result if debug_ok_result is not None else "n/a",
            debug_reason_result or "none",
            configured,
            api_id_present,
            api_hash_present,
            creation_status or "none",
            creation_reason or "none",
        )
        server_block_case = str(mytg_reason or "").strip().lower() in {
            "app_creation_server_generic_error",
            "mytelegram_cooldown_active",
        }

        session_type = self._current_session_type()
        self.logger.info("session_build_mode=%s", session_type)
        session_ok = False
        session_string = None
        session_reason = None

        from app.features.fivesim.storage import update_account_record

        self.logger.info(
            "session_build_gate configured=%s api_id_present=%s api_hash_present=%s",
            configured,
            api_id_present,
            api_hash_present,
        )

        if configured:
            self.logger.info("mytelegram_ready_for_session_build")
            self.logger.info("mytelegram_api_creation_success")
            self.logger.info("session_build_delay_start wait=30s")
            time.sleep(30)
            self.logger.info("session_prep_clear_chats_start")
            clear_chats_reason = None
            try:
                clear_chats_ok, clear_chats_reason = clear_all_telegram_chats(
                    adb=backend.adb if backend else None,
                    serial=serial,
                    logger=self.logger.getChild("telegram.clear_chats"),
                    phone_key=phone_key,
                )
            except Exception as exc:
                clear_chats_ok = False
                clear_chats_reason = f"exception:{exc}"
            if clear_chats_ok:
                self.logger.info("session_prep_clear_chats_success")
            else:
                self.logger.warning("session_prep_clear_chats_failed reason=%s", clear_chats_reason or "unknown")
            post_clear_wait = 12
            self.logger.info("session_prep_post_clear_wait=%ss", post_clear_wait)
            time.sleep(post_clear_wait)
            self.logger.info("session_build_start")
            sess_logger = self.logger.getChild(f"session.{session_type}")
            session_ok, session_string, session_reason = build_session(
                session_type=session_type,
                logger=sess_logger,
                return_string=True,
                adb=backend.adb if backend else None,
                serial=serial,
                backend=backend,
            )
            if session_type == "both":
                if not session_ok:
                    self.logger.warning("session_build_both_failed reason=%s", session_reason or "session_not_generated")
                else:
                    both_ready, missing = self._has_both_session_strings()
                    self.logger.info(
                        "session_build_both_presence pyrogram=%s telethon=%s",
                        "pyrogram" not in missing,
                        "telethon" not in missing,
                    )
                    if not both_ready:
                        session_ok = False
                        session_string = None
                        missing_text = ",".join(missing) if missing else "unknown"
                        session_reason = f"session_both_incomplete:{missing_text}"
                        self.logger.warning("session_build_both_failed reason=%s", session_reason)
                    else:
                        self.logger.info("session_build_both_success")
        elif mytg_attempt_ok and not configured:
            self.logger.warning("mytelegram_login_ok_api_missing")
            self.logger.info("session_build_skipped_missing_api_credentials")

        saved_state: Optional[str] = None
        saved_partial_reason: Optional[str] = None
        saved_rescue_needed: Optional[bool] = None
        if phone_key:
            if not configured and not mytg_attempt_ok:
                saved_state = "MYTG_PENDING"
                if server_block_case:
                    cooldown_info = self._current_mytelegram_cooldown()
                    cooldown_until = str(cooldown_info.get("next_allowed_mytg_attempt_at") or "").strip()
                    cooldown_reason_token = (
                        "mytelegram_cooldown_active"
                        if str(mytg_reason or "").strip().lower() == "mytelegram_cooldown_active"
                        else "app_creation_server_generic_error"
                    )
                    saved_partial_reason = f"mytelegram_server_block_cooldown:{cooldown_until or 'unknown'}"
                    saved_rescue_needed = False
                else:
                    saved_partial_reason = f"local_browser_failed:{mytg_reason or 'unknown'}"
                    saved_rescue_needed = True
                update_account_record(
                    phone_key,
                    {
                        "state": saved_state,
                        "preserve": True,
                        "runtime_name": runtime_name,
                        "partial_reason": saved_partial_reason,
                        "rescue_needed": saved_rescue_needed,
                        "final_status": None,
                        "telegram": {"logged_in": True},
                        "my_telegram": (
                            {
                                "configured": False,
                                "anti_abuse": {
                                    "cooldown_required": True,
                                    "cooldown_case": "telegram_server_block",
                                    "cooldown_reason": cooldown_reason_token,
                                },
                            }
                            if server_block_case
                            else {"configured": False}
                        ),
                    },
                )
            elif not configured:
                saved_state = "MYTG_API_FORM_PENDING"
                saved_partial_reason = "mytelegram_api_missing"
                saved_rescue_needed = True
                update_account_record(
                    phone_key,
                    {
                        "state": saved_state,
                        "preserve": True,
                        "runtime_name": runtime_name,
                        "partial_reason": saved_partial_reason,
                        "rescue_needed": saved_rescue_needed,
                        "final_status": None,
                        "telegram": {"logged_in": True},
                        "my_telegram": {"configured": False},
                    },
                )
            elif session_ok and session_string:
                saved_state = "COMPLETE"
                saved_partial_reason = None
                saved_rescue_needed = False
                update_account_record(
                    phone_key,
                    {
                        "state": saved_state,
                        "final_status": "COMPLETE",
                        "preserve": True,
                        "runtime_name": runtime_name,
                        "partial_reason": saved_partial_reason,
                        "rescue_needed": saved_rescue_needed,
                        "telegram": {"logged_in": True},
                        "my_telegram": {"configured": True},
                    },
                )
            else:
                saved_state = "SESSION_PENDING"
                saved_partial_reason = session_reason or "session_not_generated"
                saved_rescue_needed = True
                update_account_record(
                    phone_key,
                    {
                        "state": saved_state,
                        "preserve": True,
                        "runtime_name": runtime_name,
                        "partial_reason": saved_partial_reason,
                        "rescue_needed": saved_rescue_needed,
                        "final_status": None,
                        "telegram": {"logged_in": True},
                        "my_telegram": {"configured": True},
                    },
                )
        if saved_state in {"MYTG_PENDING", "MYTG_API_FORM_PENDING", "SESSION_PENDING"}:
            self.logger.info(
                "main_flow_partial_state_saved state=%s partial_reason=%s rescue_needed=%s",
                saved_state,
                saved_partial_reason or "none",
                bool(saved_rescue_needed),
            )
            if runtime_name:
                self.logger.info("main_flow_runtime_preserved runtime=%s", runtime_name)
            if saved_rescue_needed:
                self.logger.info("main_flow_rescue_available")
        elif saved_state == "COMPLETE":
            self.logger.info("main_flow_account_state_saved state=COMPLETE rescue_needed=false")

        if configured and session_ok and session_string:
            self.logger.info("final_success_clear_chats_start")
            final_clear_reason = None
            try:
                final_clear_ok, final_clear_reason = clear_all_telegram_chats(
                    adb=backend.adb if backend else None,
                    serial=serial,
                    logger=self.logger.getChild("telegram.clear_chats"),
                    phone_key=phone_key,
                )
            except Exception as exc:
                final_clear_ok = False
                final_clear_reason = f"exception:{exc}"
            if final_clear_ok:
                self.logger.info("final_success_clear_chats_success")
            else:
                self.logger.warning("final_success_clear_chats_failed reason=%s", final_clear_reason or "unknown")

            from app.features.fivesim.storage import ACCOUNTS_ACTIVE_DIR, ACCOUNTS_SUCCESS_DIR, move_account_to_success

            self.logger.info("final_success_account_move_start phone_key=%s", phone_key)
            src_account_path = ACCOUNTS_ACTIVE_DIR / f"{phone_key}.json"
            dst_account_path = ACCOUNTS_SUCCESS_DIR / f"{phone_key}.json"
            try:
                move_account_to_success(phone_key)
                if dst_account_path.exists() and not src_account_path.exists():
                    self.logger.info(
                        "final_success_account_move_success from=%s to=%s",
                        src_account_path,
                        dst_account_path,
                    )
                else:
                    self.logger.warning(
                        "final_success_account_move_failed reason=%s",
                        f"post_check_failed src_exists={src_account_path.exists()} dst_exists={dst_account_path.exists()}",
                    )
            except Exception as exc:
                self.logger.warning("final_success_account_move_failed reason=%s", f"exception:{exc}")

            self.logger.info(
                "main_flow_result status=success reason=%s account_state=COMPLETE partial_reason=none preserve_runtime=true rescue_needed=false",
                f"{session_type}_session_complete",
            )
            return CycleResult(
                status="success",
                reason=f"{session_type}_session_complete",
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

        if not configured and not mytg_attempt_ok:
            if server_block_case:
                cooldown_info = self._current_mytelegram_cooldown()
                cooldown_until = str(cooldown_info.get("next_allowed_mytg_attempt_at") or "").strip()
                reason = "telegram_ok_mytg_pending:mytelegram_server_block_cooldown"
                account_state = "MYTG_PENDING"
                partial_reason = f"mytelegram_server_block_cooldown:{cooldown_until or 'unknown'}"
            else:
                reason = f"local_browser_failed:{mytg_reason or 'unknown'}"
                account_state = "MYTG_PENDING"
                partial_reason = reason
        elif not configured:
            reason = "telegram_ok_mytg_pending:mytelegram_api_missing"
            account_state = "MYTG_API_FORM_PENDING"
            partial_reason = "mytelegram_api_missing"
        else:
            reason = "telegram_ok_session_pending" if not session_reason else f"telegram_ok_session_pending:{session_reason}"
            account_state = "SESSION_PENDING"
            partial_reason = (session_reason or "session_not_generated")
        result_rescue_needed = not (server_block_case and (not configured) and (not mytg_attempt_ok))
        self.logger.info(
            "main_flow_result status=partial reason=%s account_state=%s partial_reason=%s preserve_runtime=true rescue_needed=%s",
            reason,
            account_state,
            partial_reason,
            result_rescue_needed,
        )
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
            mytelegram_ready=configured,
        )

    def _log_debug_fallback_wait(self, *, reason: str | None, wait_seconds: int, tick_seconds: int = 30) -> None:
        total = max(int(wait_seconds), 0)
        self.logger.info(
            "main_flow_debug_fallback_wait_started reason=%s wait_seconds=%s",
            reason or "unknown",
            total,
        )
        remaining = total
        while remaining > 0:
            sleep_for = tick_seconds if remaining > tick_seconds else remaining
            time.sleep(sleep_for)
            remaining -= sleep_for
            if remaining > 0:
                self.logger.info(
                    "main_flow_debug_fallback_wait_remaining seconds=%s reason=%s",
                    remaining,
                    reason or "unknown",
                )
        self.logger.info("main_flow_debug_fallback_wait_finished reason=%s", reason or "unknown")

    def _current_phone_key(self) -> Optional[str]:
        try:
            from app.features.fivesim.storage import load_current_account_record
        except Exception:
            return None
        record = load_current_account_record() or {}
        return record.get("phone_key")

    def _current_mytelegram_readiness(self) -> Dict[str, Any]:
        readiness: Dict[str, Any] = {
            "configured": False,
            "api_id_present": False,
            "api_hash_present": False,
            "creation_status": None,
            "creation_reason": None,
        }
        try:
            from app.features.fivesim.storage import load_current_account_record
            record = load_current_account_record() or {}
        except Exception:
            return readiness

        mt_block = record.get("my_telegram") or {}
        api_id_present = bool(mt_block.get("api_id"))
        api_hash_present = bool(mt_block.get("api_hash"))
        readiness["api_id_present"] = api_id_present
        readiness["api_hash_present"] = api_hash_present
        readiness["configured"] = bool(api_id_present and api_hash_present)
        readiness["creation_status"] = mt_block.get("creation_status")
        readiness["creation_reason"] = mt_block.get("creation_reason")
        return readiness

    def _current_mytelegram_cooldown(self) -> Dict[str, Any]:
        info: Dict[str, Any] = {
            "next_allowed_mytg_attempt_at": None,
            "cooldown_case": None,
            "cooldown_reason": None,
            "cooldown_tier": None,
            "cooldown_required": False,
        }
        try:
            from app.features.fivesim.storage import load_current_account_record
            record = load_current_account_record() or {}
        except Exception:
            return info
        mt_block = record.get("my_telegram") if isinstance(record.get("my_telegram"), dict) else {}
        anti = mt_block.get("anti_abuse") if isinstance(mt_block.get("anti_abuse"), dict) else {}
        info["next_allowed_mytg_attempt_at"] = mt_block.get("next_allowed_mytg_attempt_at")
        info["cooldown_case"] = anti.get("cooldown_case")
        info["cooldown_reason"] = anti.get("cooldown_reason")
        info["cooldown_tier"] = anti.get("cooldown_tier")
        info["cooldown_required"] = bool(anti.get("cooldown_required"))
        return info

    def _is_mytg_debug_fallback_reason(self, reason: str | None) -> bool:
        token = str(reason or "").strip().lower()
        if not token:
            return False
        return token in MYTG_DEBUG_FALLBACK_REASONS

    def _is_mytg_debug_fallback_cooldown_reason(self, reason: str | None) -> bool:
        token = str(reason or "").strip().lower()
        if not token:
            return False
        return token in MYTG_DEBUG_FALLBACK_COOLDOWN_REASONS

    def _current_session_type(self) -> str:
        try:
            from app.features.fivesim.storage import load_current_account_record
        except Exception:
            return "both"
        record = load_current_account_record() or {}
        return record.get("session_type") or "both"

    def _has_both_session_strings(self) -> tuple[bool, list[str]]:
        try:
            from app.features.fivesim.storage import load_current_account_record
            record = load_current_account_record() or {}
        except Exception:
            return False, ["pyrogram", "telethon"]
        missing: list[str] = []
        pyrogram_block = record.get("pyrogram") or {}
        telethon_block = record.get("telethon") or {}
        if not (isinstance(pyrogram_block, dict) and pyrogram_block.get("session_string")):
            missing.append("pyrogram")
        if not (isinstance(telethon_block, dict) and telethon_block.get("session_string")):
            missing.append("telethon")
        return len(missing) == 0, missing

    def _record_cycle_outcome(self, result: CycleResult) -> None:
        """Update job counters/status based on a completed cycle."""
        job = self.job_service.get_current_job() if hasattr(self.job_service, "get_current_job") else None
        if not job:
            return

        # Stop reasons update job status only for hard-stop / no-resource cases.
        if result.stop_reason in {"no_proxies", "no_balance", "no_number", "no_ldplayer_backend"}:
            self.job_service.update_job(job.id, status="stopped", stop_reason=result.stop_reason)

        attempts_count = int(getattr(job, "attempts_count", 0) or 0) + 1
        failed_attempts_count = int(getattr(job, "failed_attempts_count", 0) or 0)
        stage1_parked_counts_toward_target = (
            result.status == "partial"
            and str(result.reason or "").strip() == "stage1_ready_parked_for_later"
            and str(result.account_state or "").strip() == "MYTG_PENDING"
        )
        if result.status in {"partial", "failed"} and not stage1_parked_counts_toward_target:
            failed_attempts_count += 1

        # Counters
        if result.status == "success":
            self.job_service.update_job(
                job.id,
                completed_count=job.completed_count + 1,
                partial_count=job.partial_count,
                failed_count=job.failed_count,
                attempts_count=attempts_count,
                failed_attempts_count=failed_attempts_count,
            )
        elif result.status == "partial":
            completed_like_count = job.completed_count + (1 if stage1_parked_counts_toward_target else 0)
            self.job_service.update_job(
                job.id,
                completed_count=completed_like_count,
                partial_count=job.partial_count + 1,
                failed_count=job.failed_count,
                attempts_count=attempts_count,
                failed_attempts_count=failed_attempts_count,
            )
            if stage1_parked_counts_toward_target:
                self.logger.info(
                    "stage1_parked_counts_toward_target phone_key=%s workflow_state=%s",
                    result.phone_key or "unknown",
                    WORKFLOW_STATE_STAGE1_READY,
                )
                self.logger.info(
                    "job_target_progress_updated completed_like_count=%s target=%s",
                    completed_like_count,
                    job.target_count,
                )
        elif result.status == "failed":
            self.job_service.update_job(
                job.id,
                completed_count=job.completed_count,
                partial_count=job.partial_count,
                failed_count=job.failed_count + 1,
                attempts_count=attempts_count,
                failed_attempts_count=failed_attempts_count,
            )

    def _collect_preserved_runtime_names(self) -> set[str]:
        """Scan account files for preserved runtimes to skip cleanup."""
        return set(self._collect_reserved_runtime_owners().keys())

    def _collect_reserved_runtime_owners(self) -> dict[str, str]:
        owners: dict[str, str] = {}
        try:
            from pathlib import Path
            import json

            base = Path("data/accounts/active")
            if not base.exists():
                return owners
            for path in base.glob("*.json"):
                try:
                    data = json.loads(path.read_text(encoding="utf-8") or "{}")
                except Exception:
                    continue
                if not isinstance(data, dict):
                    continue
                state = str(data.get("state") or "").strip()
                if state not in PARKED_DEFERRED_STATES:
                    continue
                if not data.get("preserve"):
                    continue
                runtime_name = str(data.get("runtime_name") or "").strip()
                if not runtime_name:
                    continue
                phone_key = str(data.get("phone_key") or "").strip() or path.stem
                existing_owner = owners.get(runtime_name)
                if existing_owner and existing_owner != phone_key:
                    self.logger.warning(
                        "runtime_reserved_owner_conflict runtime_name=%s owner_phone_key=%s duplicate_phone_key=%s",
                        runtime_name,
                        existing_owner,
                        phone_key,
                    )
                    continue
                owners[runtime_name] = phone_key
        except Exception:
            return owners
        return owners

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
            {
                "state": "FAILED",
                "workflow_state": WORKFLOW_STATE_FAILED_HARD,
                "failure": {"has_failed": True, "step": reason, "reason": reason},
                "preserve": False,
            },
        )
