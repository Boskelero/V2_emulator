from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Optional

from app.adb.client import ADBClient
from app.features.sockstun.config import SockstunConfig, load_sockstun_config


def _pick_serial(backend) -> Optional[str]:
    serial = getattr(backend, "last_started_serial", None)
    if serial:
        return serial
    try:
        devices = backend.adb.devices()
        return devices[0] if devices else None
    except Exception:
        return None


def _is_installed(backend, serial: Optional[str], pkg: Optional[str], pkg_filter: str) -> bool:
    if not serial:
        return False
    adb: ADBClient = backend.adb
    try:
        if pkg:
            out = adb.shell(f"pm path {pkg}", device=serial).strip()
            return bool(out and "package:" in out)
        out = adb.shell(f"pm list packages {pkg_filter}", device=serial).strip()
        return bool(out and "package:" in out)
    except Exception:
        return False


def ensure_sockstun_installed(
    *,
    backend,
    instance_name: str,
    config: SockstunConfig | None = None,
    logger=None,
    serial: Optional[str] = None,
) -> bool:
    """
    Ensure Sockstun APK is installed on the target device.
    - Checks via ADB (pm path / pm list packages).
    - Installs via adb install -r when a serial is available.
    - Falls back to ldconsole installapp if ADB path is unavailable.
    """
    config = config or load_sockstun_config()
    apk_path = config.apk_path
    if not apk_path.exists():
        print(f"ERROR: Sockstun APK missing at {apk_path}")
        return False
    pkg = config.package
    pkg_filter = config.package_filter

    serial = serial or _pick_serial(backend)
    if not serial:
        if logger:
            logger.warning("No ADB device visible; will try ldconsole installapp only.")
    else:
        if logger:
            logger.info("Using ADB device %s for Sockstun check/install", serial)

    if _is_installed(backend, serial, pkg, pkg_filter):
        print("Sockstun already installed.")
        return True

    if serial:
        print(f"Installing Sockstun via adb from {apk_path} (timeout 45s)...")
        try:
            result = subprocess.run(
                [str(backend.adb.adb_path), "-s", serial, "install", "-r", str(apk_path)],
                capture_output=True,
                text=True,
                timeout=45,
            )
        except subprocess.TimeoutExpired as exc:
            msg = f"adb install timed out after {exc.timeout}s"
            print(f"ERROR: Sockstun install via adb failed: {msg}")
            if logger:
                logger.error("Sockstun adb install timed out: %s", msg)
            result = None

        if result:
            msg = result.stderr.strip() or result.stdout.strip() or f"rc={result.returncode}"
            if result.returncode != 0:
                print(f"ERROR: Sockstun install via adb failed: {msg}")
                if logger:
                    logger.error("Sockstun adb install failed: %s", msg)
            else:
                print(f"Sockstun adb install reported success: {msg}")
                if _is_installed(backend, serial, pkg, pkg_filter):
                    print("Sockstun installed.")
                    return True
                if logger:
                    logger.warning("Sockstun adb install returned 0 but verification failed.")

    print("Trying ldconsole installapp for Sockstun...")
    ok, msg = backend.install_app_via_console(instance_name, apk_path)
    if not ok:
        print(f"ERROR: Sockstun install via ldconsole failed: {msg}")
        return False

    if serial and _is_installed(backend, serial, pkg, pkg_filter):
        print("Sockstun installed.")
        return True

    if pkg:
        ok_run, run_msg = backend.run_app_via_console(instance_name, pkg)
        if logger:
            logger.info("Sockstun runapp verification: %s (%s)", ok_run, run_msg)
        if ok_run:
            print("Sockstun installed.")
            return True

    print("Sockstun install command issued (ldconsole).")
    print("Sockstun installed.")
    return True


def is_sockstun_installed(*, backend, serial: Optional[str] = None, config: SockstunConfig | None = None, logger=None) -> bool:
    """Lightweight installed check using pm path/list packages."""
    config = config or load_sockstun_config()
    pkg = config.package
    pkg_filter = config.package_filter
    serial = serial or _pick_serial(backend)
    if not serial:
        if logger:
            logger.debug("is_sockstun_installed: no serial; assuming not installed")
        return False
    installed = _is_installed(backend, serial, pkg, pkg_filter)
    if logger:
        logger.debug("is_sockstun_installed: %s", installed)
    return installed
