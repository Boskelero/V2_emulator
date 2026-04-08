from __future__ import annotations

import time
from pathlib import Path
import urllib.request
import json
from typing import Optional, Tuple

from app.features.sockstun.config import SockstunConfig
from app.features.sockstun.installer import ensure_sockstun_installed, is_sockstun_installed
from app.features.sockstun.set_proxy import set_proxy as apply_proxy, persist_proxy_to_account
from app.features.sockstun.verify_ip import verify_ip


def setup_proxy_with_retry(
    *,
    backend,
    instance_name: str,
    config: SockstunConfig,
    serial: Optional[str],
    logger=None,
    max_attempts: int = 3,
) -> Tuple[bool, Optional[str], Optional[str]]:
    """
    Install (if needed), launch, apply next proxy, verify IP, and persist only on success.
    Consumes one proxy per attempt. Returns (ok, proxy_line, device_ip).
    """
    cfg = _resolve_paths(config)
    if not serial:
        print("ERROR: No ADB serial; aborting proxy setup.")
        return False, None, None

    # Install if needed
    print("[DEBUG] setup_flow: starting; max_attempts=%s" % max_attempts)
    ok_install = ensure_sockstun_installed(
        backend=backend,
        instance_name=instance_name,
        config=cfg,
        serial=serial,
        logger=logger,
    )
    if not ok_install:
        print("ERROR: Sockstun install failed.")
        return False, None, None

    # Refresh serial if installer set it
    serial = getattr(backend, "last_started_serial", None) or serial

    _launch_sockstun(backend, instance_name, cfg.package, serial, logger)

    attempts = 0
    while attempts < max_attempts:
        ok_apply, proxy_line = apply_proxy(serial=serial, adb=backend.adb, config=cfg, logger=logger)
        if not ok_apply or not proxy_line:
            print("ERROR: No proxy applied (proxy list empty?).")
            return False, None, None

        device_ip = verify_ip(adb=backend.adb, serial=serial)
        host_ip = _host_ip_quiet()

        _consume_proxy_line(proxy_line, cfg.proxy_list_path, logger)

        if device_ip and host_ip and device_ip != host_ip:
            print("Proxy gate passed (device IP differs from host IP).")
            print("Persisting verified proxy to active account...")
            print(f"[DEBUG] setup_flow: proxy_line={proxy_line}")
            persist_proxy_to_account(proxy_line, logger=logger)
            print(f"SUCCESS: Proxy verified and saved. Device IP: {device_ip} Host IP: {host_ip}")
            return True, proxy_line, device_ip
        else:
            reason = []
            if not device_ip:
                reason.append("device IP missing")
            if not host_ip:
                reason.append("host IP missing")
            if device_ip and host_ip and device_ip == host_ip:
                reason.append("device IP matches host IP (proxy inactive)")
            reason_txt = "; ".join(reason) or "proxy gate failed"
            print(f"Proxy verification failed: {reason_txt}.")

        attempts += 1
        print(f"Proxy failed verification (attempt {attempts}). Trying next proxy...")
        time.sleep(0.8)

    print(f"Failed to verify proxy after {max_attempts} attempts.")
    return False, None, None


def _launch_sockstun(backend, instance_name: str, pkg: str, serial: str, logger=None):
    adb = backend.adb
    print("Launching Sockstun...")
    launched = False
    try:
        adb.shell(f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1", device=serial)
        launched = True
        print("Sockstun launch via adb monkey issued.")
    except Exception as exc:
        if logger:
            logger.info("Sockstun adb launch failed: %s", exc)

    if not launched:
        ok, msg_run = backend.run_app_via_console(instance_name, pkg)
        print("ldconsole runapp:", "ok" if ok else f"failed ({msg_run})")
        if logger:
            logger.info("Sockstun runapp via ldconsole ok=%s msg=%s", ok, msg_run)

    time.sleep(1.0)


def _consume_proxy_line(proxy_line: str, proxy_list_path: Path, logger=None):
    if not proxy_list_path.exists():
        return
    lines = [ln for ln in proxy_list_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    try:
        lines.remove(proxy_line)
    except ValueError:
        if lines:
            lines = lines[1:]
    proxy_list_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    if logger:
        logger.info("Consumed proxy: %s (remaining=%d)", proxy_line, len(lines))


def _resolve_paths(cfg: SockstunConfig) -> SockstunConfig:
    apk_path = cfg.apk_path
    if not apk_path.is_absolute():
        apk_path = (Path.cwd() / apk_path).resolve()
    proxy_path = cfg.proxy_list_path
    if not proxy_path.is_absolute():
        proxy_path = (Path.cwd() / proxy_path).resolve()
    return SockstunConfig(
        package=cfg.package,
        package_filter=cfg.package_filter,
        apk_path=apk_path,
        proxy_list_path=proxy_path,
    )


def _host_ip_quiet(timeout: int = 8) -> Optional[str]:
    url = "https://api.ipify.org?format=json"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            payload = resp.read().decode("utf-8")
        data = json.loads(payload)
        return data.get("ip")
    except Exception:
        return None
