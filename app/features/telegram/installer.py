from __future__ import annotations

import subprocess
import time
import tempfile
import shutil
import urllib.request
import json
import re
from pathlib import Path
from typing import Optional, Tuple

from app.features.telegram.config import TelegramConfig, load_telegram_config
from app.features.sockstun.verify_ip import verify_ip as device_verify_ip


def _classify_install_popup_reason(*parts: Optional[str]) -> Optional[str]:
    text = " ".join((p or "").lower() for p in parts if p)
    if not text:
        return None
    if "the file is occupied by other programs" in text or "file is occupied by other programs" in text:
        return "install_popup_file_occupied"
    if "installation failed" in text:
        return "ldplayer_install_popup_failed"
    return None



def check_proxy_ip_allowed(
    config: TelegramConfig,
    logger=None,
    *,
    adb=None,
    serial: Optional[str] = None,
) -> Tuple[bool, Optional[str], Optional[str], str]:
    """
    Return (allowed?, device_ip, host_ip, reason).
    Allowed only when device_ip and host_ip exist and differ.
    """
    device_ip = None

    if adb:
        device_ip = device_verify_ip(adb=adb, serial=serial, print_result=False)

    host_ip = _host_ip_quiet()

    if not device_ip:
        reason = "blocked-device-ip-missing"
        allowed = False
    elif not host_ip:
        reason = "blocked-host-ip-missing"
        allowed = False
    elif device_ip == host_ip:
        reason = "blocked-ip-match-host"
        allowed = False
    else:
        reason = "allowed-proxy-active"
        allowed = True

    if logger:
        logger.info("Telegram IP check: device=%s host=%s allowed=%s reason=%s", device_ip, host_ip, allowed, reason)
    return allowed, device_ip, host_ip, reason


def _host_ip_quiet(timeout: int = 8) -> Optional[str]:
    """Fetch host public IP without printing to console."""
    url = "https://api.ipify.org?format=json"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            payload = resp.read().decode("utf-8")
        data = json.loads(payload)
        return data.get("ip")
    except Exception:
        return None


def _pick_serial(backend) -> Optional[str]:
    serial = getattr(backend, "last_started_serial", None)
    if serial:
        return serial
    try:
        devices = backend.adb.devices()
        return devices[0] if devices else None
    except Exception:
        return None


def _is_installed(backend, serial: Optional[str], pkg: str) -> bool:
    if not serial:
        return False
    try:
        out = backend.adb.shell(f"pm path {pkg}", device=serial).strip()
        return bool(out and "package:" in out)
    except Exception:
        return False


def _package_present(backend, serial: Optional[str], pkg: str) -> bool:
    """Check package presence via multiple signals."""
    if not serial:
        return False
    # pm path
    if _is_installed(backend, serial, pkg):
        return True
    # cmd package list packages
    try:
        out = backend.adb.shell(f"cmd package list packages {pkg}", device=serial)
        if out and pkg in out:
            return True
    except Exception:
        pass
    # dumpsys package
    try:
        out = backend.adb.shell(f"dumpsys package {pkg}", device=serial)
        if out and f"Package [{pkg}]" in out:
            return True
    except Exception:
        pass
    return False


def _wait_for_package(backend, serial: Optional[str], hint_pkg: str, attempts: int = 15, delay: float = 0.8, logger=None) -> Optional[str]:
    for _ in range(attempts):
        detected = _detect_telegram_package(backend, serial, logger=logger)
        if detected:
            return detected
        if hint_pkg and _package_present(backend, serial, hint_pkg):
            return hint_pkg
        time.sleep(delay)
    if logger:
        logger.debug("wait_for_package: no telegram package found after %d attempts", attempts)
    return None


def _process_running(backend, serial: Optional[str], pkg: str, logger=None) -> bool:
    if not serial:
        return False
    try:
        out = backend.adb.shell(f"pidof {pkg}", device=serial)
        if out and out.strip():
            return True
    except Exception:
        pass
    try:
        out = backend.adb.shell("ps -A", device=serial)
        for line in (out or "").splitlines():
            if pkg in line:
                return True
    except Exception as exc:
        if logger:
            logger.debug("process check failed: %s", exc)
    return False


def _detect_telegram_package(backend, serial: Optional[str], logger=None) -> Optional[str]:
    """Find installed telegram-like package via package manager."""
    if not serial:
        return None
    candidates: list[str] = []
    cmds = [
        "cmd package list packages telegram",
        "pm list packages telegram",
    ]
    for cmd in cmds:
        try:
            out = backend.adb.shell(cmd, device=serial) or ""
        except Exception as exc:
            if logger:
                logger.debug("package detect cmd failed (%s): %s", cmd, exc)
            continue
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("package:"):
                line = line.split("package:")[-1].strip()
            if "telegram" in line and line not in candidates:
                candidates.append(line)
    return candidates[0] if candidates else None


def is_telegram_installed(*, backend, serial: Optional[str] = None, config: TelegramConfig | None = None, logger=None) -> bool:
    cfg = config or load_telegram_config()
    serial = serial or _pick_serial(backend)
    installed = _is_installed(backend, serial, cfg.package)
    if logger:
        logger.debug("Telegram installed check (%s): %s", serial, installed)
    return installed


def ensure_telegram_installed(
    *,
    backend,
    instance_name: str,
    config: TelegramConfig | None = None,
    logger=None,
    serial: Optional[str] = None,
    launch_after: bool = False,
    force_reinstall: bool = False,
    return_reason: bool = False,
) -> bool | tuple[bool, Optional[str]]:
    """Ensure Telegram APK is installed on the device."""
    cfg = config or load_telegram_config()
    failure_reason: Optional[str] = None

    def _done(ok: bool) -> bool | tuple[bool, Optional[str]]:
        if return_reason:
            return ok, (None if ok else (failure_reason or "telegram_install_failed"))
        return ok

    apk_path = cfg.apk_path
    if not apk_path.exists():
        print(f"ERROR: Telegram APK missing at {apk_path}")
        if logger:
            logger.error("Telegram APK missing at %s", apk_path)
        failure_reason = "telegram_apk_missing"
        return _done(False)

    serial = serial or _pick_serial(backend)
    installed_now = _is_installed(backend, serial, cfg.package)
    detected_pkg = _detect_telegram_package(backend, serial, logger=logger) or cfg.package

    if installed_now and force_reinstall:
        print("Telegram already installed; uninstalling before reinstall...")
        if serial:
            result = subprocess.run(
                [str(backend.adb.adb_path), "-s", serial, "uninstall", detected_pkg],
                capture_output=True,
                text=True,
            )
            if result.returncode != 0:
                msg = result.stderr.strip() or result.stdout.strip() or f"rc={result.returncode}"
                print(f"ERROR: Telegram uninstall failed: {msg}")
                if logger:
                    logger.error("Telegram uninstall failed: %s", msg)
                failure_reason = "telegram_uninstall_failed"
                return _done(False)
            time.sleep(1)
            print("Telegram uninstalled.")
        else:
            print("ERROR: Cannot uninstall Telegram without an ADB device.")
            if logger:
                logger.error("Cannot uninstall Telegram: no ADB serial available.")
            failure_reason = "no_adb_serial"
            return _done(False)
        installed_now = False

    if installed_now:
        print(f"Telegram already installed (package={detected_pkg}).")
        _maybe_update_account_package(detected_pkg, logger)
        if launch_after:
            launch_telegram(
                backend=backend,
                instance_name=instance_name,
                config=cfg,
                serial=serial,
                logger=logger,
                package_override=detected_pkg,
            )
        return _done(True)

    if serial:
        print(f"Installing Telegram via adb from {apk_path} ...")
        try:
            result = subprocess.run(
                [str(backend.adb.adb_path), "-s", serial, "install", "-r", str(apk_path)],
                capture_output=True,
                text=True,
                timeout=90,
            )
            combined = (result.stdout + "\n" + result.stderr).strip()
            adb_success = result.returncode == 0 or "success" in combined.lower()
        except subprocess.TimeoutExpired as exc:
            combined = f"adb install timed out after {exc.timeout}s"
            adb_success = False
            popup_reason = _classify_install_popup_reason(combined)
            if popup_reason:
                failure_reason = popup_reason
                if logger:
                    logger.warning("install_popup_detected app=telegram reason=%s", popup_reason)
        if adb_success:
            print("Waiting for Telegram package to appear (adb)...")
            pkg_found = _wait_for_package(backend, serial, cfg.package, attempts=15, delay=0.8, logger=logger)
            if pkg_found:
                detected_pkg = pkg_found
                print(f"Telegram installed via adb (confirmed package={detected_pkg}).")
                _maybe_update_account_package(detected_pkg, logger)
                if launch_after:
                    launch_telegram(
                        backend=backend,
                        instance_name=instance_name,
                        config=cfg,
                        serial=serial,
                        logger=logger,
                        package_override=detected_pkg,
                    )
                return _done(True)
            else:
                print("WARNING: adb reported success but package not visible after waits; will try ldconsole.")
                if logger:
                    logger.warning("adb install reported success but package not visible after waits; continuing with ldconsole.")
        else:
            msg = combined or f"rc={result.returncode}"
            print(f"WARNING: Telegram install via adb failed: {msg} (will try ldconsole next)")
            if logger:
                logger.error("Telegram adb install failed: %s", msg)
            popup_reason = _classify_install_popup_reason(msg)
            if popup_reason:
                failure_reason = popup_reason
                if logger:
                    logger.warning("install_popup_detected app=telegram reason=%s", popup_reason)

    detected_pkg = _detect_telegram_package(backend, serial, logger=logger) or detected_pkg
    if _package_present(backend, serial, detected_pkg):
        print(f"Telegram already installed (package={detected_pkg}).")
        _maybe_update_account_package(detected_pkg, logger)
        if launch_after:
            launch_telegram(
                backend=backend,
                instance_name=instance_name,
                config=cfg,
                serial=serial,
                logger=logger,
                package_override=detected_pkg,
            )
        return _done(True)

    print("Installing Telegram via ldconsole (temp copy)...")
    # copy apk to a temp location to avoid file-lock issues
    temp_dir = Path(tempfile.mkdtemp())
    tmp_path = temp_dir / apk_path.name
    shutil.copy2(apk_path, tmp_path)
    ok, msg = backend.install_app_via_console(instance_name, tmp_path)
    # best-effort cleanup to avoid WinError 32
    for _ in range(3):
        try:
            tmp_path.unlink(missing_ok=True)
            temp_dir.rmdir()
            break
        except Exception:
            time.sleep(0.5)
    if not ok:
        print(f"ERROR: Telegram install via ldconsole failed: {msg}")
        if logger:
            logger.error("Telegram ldconsole install failed: %s", msg)
        popup_reason = _classify_install_popup_reason(msg)
        if popup_reason:
            failure_reason = popup_reason
            if logger:
                logger.warning("install_popup_detected app=telegram reason=%s", popup_reason)
        return _done(False)

    # Verify after ldconsole install (allow some boot time)
    if serial:
        print("Waiting for Telegram package to appear (ldconsole)...")
        pkg_found = _wait_for_package(backend, serial, cfg.package, attempts=12, delay=1.0, logger=logger)
        if pkg_found:
            detected_pkg = pkg_found
            print(f"Telegram installed via ldconsole (confirmed package={detected_pkg}).")
            _maybe_update_account_package(detected_pkg, logger)
            if launch_after:
                launch_telegram(
                    backend=backend,
                    instance_name=instance_name,
                    config=cfg,
                    serial=serial,
                    logger=logger,
                    package_override=detected_pkg,
                )
            return _done(True)

    ok_run, run_msg = backend.run_app_via_console(instance_name, cfg.package)
    if ok_run:
        print("Telegram installed via ldconsole (runapp verify).")
        if launch_after:
            launch_telegram(backend=backend, instance_name=instance_name, config=cfg, serial=serial, logger=logger)
        return _done(True)
    if logger:
        logger.warning("Telegram installapp succeeded but verification failed: %s", run_msg)
    print("Telegram install command issued (ldconsole).")
    return _done(True)


def launch_telegram(
    *,
    backend,
    instance_name: str,
    config: TelegramConfig | None = None,
    serial: Optional[str] = None,
    logger=None,
    package_override: Optional[str] = None,
) -> None:
    cfg = config or load_telegram_config()
    serial = serial or _pick_serial(backend)
    pkg = package_override or cfg.package

    launched = False

    def _focus_info() -> tuple[bool, str]:
        if not serial:
            return False, ""
        try:
            out = backend.adb.shell("dumpsys window windows", device=serial) or ""
            focus_line = ""
            for line in out.splitlines():
                if "mCurrentFocus" in line or "mFocusedApp" in line:
                    focus_line = line.strip()
                    break
            if "InputMethod" in focus_line:
                return False, focus_line
            return (pkg in focus_line), focus_line or "(no focus line)"
        except Exception as exc:
            if logger:
                logger.debug("focus check failed: %s", exc)
            return False, ""

    def _activity_state() -> tuple[bool, str]:
        if not serial:
            return False, ""
        try:
            out = backend.adb.shell("dumpsys activity activities", device=serial) or ""
            resumed_line = ""
            for line in out.splitlines():
                if any(key in line for key in ("topResumedActivity", "topResumed", "ResumedActivity")):
                    if "InputMethod" in line:
                        continue
                    resumed_line = line.strip()
                    break
            ok = pkg in resumed_line
            return ok, resumed_line or "(no resumed line)"
        except Exception as exc:
            if logger:
                logger.debug("activity resumed check failed: %s", exc)
            return False, ""

    def _process_ok() -> tuple[bool, str]:
        if not serial:
            return False, ""
        try:
            out = backend.adb.shell(f"pidof {pkg}", device=serial)
            if out and out.strip():
                return True, f"pidof -> {out.strip()}"
        except Exception:
            pass
        try:
            out = backend.adb.shell("ps -A", device=serial)
            for line in (out or "").splitlines():
                if pkg in line:
                    return True, f"ps -> {line.strip()}"
        except Exception as exc:
            if logger:
                logger.debug("process check failed: %s", exc)
        return False, ""

    def _log_state(tag: str):
        focus_ok, focus_line = _focus_info()
        act_ok, act_line = _activity_state()
        proc_ok, proc_line = _process_ok()
        if logger:
            logger.info(
                "[telegram launch %s] focus_ok=%s focus=%s act_ok=%s act=%s proc_ok=%s proc=%s",
                tag,
                focus_ok,
                focus_line,
                act_ok,
                act_line,
                proc_ok,
                proc_line,
            )
        return focus_ok, act_ok, proc_ok

    def _ld_runapp(tag: str) -> bool:
        ok, msg = backend.run_app_via_console(instance_name, pkg)
        print(f"ldconsole runapp ({tag}):", "ok" if ok else f"failed ({msg})")
        if logger:
            logger.info("Telegram runapp via ldconsole (%s): ok=%s msg=%s", tag, ok, msg)
        return ok

    def _discover_components() -> list[str]:
        comps: list[str] = []
        if not serial:
            return comps
        texts = []
        for cmd in [
            f"cmd package resolve-activity --brief {pkg}",
            f"cmd package resolve-activity {pkg}",
            f"dumpsys package {pkg}",
            f"pm dump {pkg}",
        ]:
            try:
                out = backend.adb.shell(cmd, device=serial) or ""
                texts.append(out)
            except Exception as exc:
                if logger:
                    logger.debug("discover command failed (%s): %s", cmd, exc)
        pattern = re.compile(r"([A-Za-z0-9_.$]+/[A-Za-z0-9_.$]+)")
        for text in texts:
            for m in pattern.findall(text):
                if pkg in m and m not in comps:
                    comps.append(m)
            # look specifically for LaunchActivity lines
            for line in text.splitlines():
                if "LaunchActivity" in line and pkg in line and "/" in line:
                    cand = line.strip().split()[-1]
                    if cand not in comps:
                        comps.append(cand)
        return comps

    def _resolve_activity() -> Optional[str]:
        candidates: list[str] = []
        if cfg.launcher_activity and cfg.launcher_activity.startswith(pkg):
            if logger:
                logger.info("Using configured launcher activity: %s", cfg.launcher_activity)
            candidates.append(cfg.launcher_activity)
        elif cfg.launcher_activity and not cfg.launcher_activity.startswith(pkg):
            if logger:
                logger.info("Configured launcher does not match installed package; ignoring: %s", cfg.launcher_activity)
        candidates.extend(_discover_components())
        if candidates and logger:
            logger.debug("Discovered launcher candidates: %s", candidates)
        return candidates[0] if candidates else None

    activity = _resolve_activity()

    print("Detecting Telegram package...")
    print(f"Detected Telegram package: {pkg}")
    if logger:
        logger.info("Resolved launcher activity: %s", activity or "not resolved")
    _log_state("before")

    if serial:
        try:
            backend.adb.shell("input keyevent 3", device=serial)  # HOME
            time.sleep(0.5)
        except Exception:
            pass

        if activity:
            print("Launching Telegram...")
            try:
                out = backend.adb.shell(f"am start -W -n {activity}", device=serial)
                out_text = (out or "").lower()
                if logger:
                    logger.info("am start output: %s", (out or "").strip())
                if "error type 3" in out_text or "does not exist" in out_text:
                    if logger:
                        logger.warning("Configured/selected activity invalid: %s", activity)
                else:
                    launched = True
            except Exception as exc:
                print(f"WARNING: ADB am start failed: {exc}")
                if logger:
                    logger.warning("Telegram ADB launch failed: %s", exc)

        if not launched:
            print("Launching Telegram (monkey fallback)...")
            try:
                out = backend.adb.shell(f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1", device=serial)
                if logger:
                    logger.info("monkey output: %s", (out or "").strip())
                launched = True
            except Exception as exc:
                print(f"WARNING: ADB monkey launch failed: {exc}")
                if logger:
                    logger.warning("Telegram ADB monkey launch failed: %s", exc)

    if not launched:
        print("Launching Telegram (ldconsole)...")
        launched = _ld_runapp("primary") or launched

    focus_ok, act_ok, proc_ok = _log_state("post-launch")
    for _ in range(3):
        if focus_ok or act_ok:
            break
        time.sleep(1.0)
        focus_ok, act_ok, proc_ok = _log_state("poll")

    if not (focus_ok or act_ok):
        launched = _ld_runapp("retry") or launched
        time.sleep(2)
        focus_ok, act_ok, proc_ok = _log_state("after-retry")

    if focus_ok or act_ok:
        print("Telegram opened successfully.")
        _maybe_update_account_package(pkg, logger)
    elif proc_ok:
        print("Telegram running (not in foreground).")
        _maybe_update_account_package(pkg, logger)
    else:
        print("Telegram launch failed.")

    return None


def _maybe_update_account_package(package: Optional[str], logger=None):
    if not package:
        return
    from app.features.fivesim.storage import load_current_account_record, update_account_record

    account = load_current_account_record() or {}
    phone_key = account.get("phone_key")
    if not phone_key:
        return
    current_pkg = (account.get("telegram") or {}).get("package")
    if current_pkg == package:
        return
    update_account_record(phone_key, {"telegram": {"package": package}})
    if logger:
        logger.info("Updated telegram.package in account to %s", package)
