from __future__ import annotations

from pathlib import Path
from typing import Optional

from app.features.sockstun.config import SockstunConfig
from app.features.sockstun.installer import is_sockstun_installed
from app.features.fivesim.storage import (
    load_current_account_record,
    update_current_account,
    update_account_record,
)


def reset_proxy_flow(
    *,
    backend,
    instance_name: str,
    config: SockstunConfig,
    serial: Optional[str],
    logger=None,
):
    """
    Reset/rotate-prep action:
    - uninstall Sockstun (best effort)
    - remove the current/next proxy from proxy-list.txt
    - clear proxy info in the current account JSON
    - instruct user to run option 9 next
    """
    cfg = _resolve_config_paths(config)
    pkg = cfg.package

    if not serial:
        print("ERROR: No ADB serial; aborting reset.")
        return

    print(f"Sockstun package: {pkg}")
    print(f"Proxy list: {cfg.proxy_list_path}")

    _uninstall_sockstun(backend, serial, pkg, logger)
    _consume_one_proxy(cfg.proxy_list_path, logger)
    _clear_account_proxy(logger)

    print("Proxy reset complete. Run option 9 to install Sockstun and apply the next proxy.")


def _resolve_config_paths(cfg: SockstunConfig) -> SockstunConfig:
    proxy_list_path = cfg.proxy_list_path
    if not proxy_list_path.is_absolute():
        proxy_list_path = (Path.cwd() / proxy_list_path).resolve()
    apk_path = cfg.apk_path
    if not apk_path.is_absolute():
        apk_path = (Path.cwd() / apk_path).resolve()
    return SockstunConfig(
        package=cfg.package,
        package_filter=cfg.package_filter,
        apk_path=apk_path,
        proxy_list_path=proxy_list_path,
    )


def _uninstall_sockstun(backend, serial: str, pkg: str, logger=None):
    try:
        out = backend.adb.shell(f"pm uninstall {pkg}", device=serial)
        installed_after = is_sockstun_installed(backend=backend, serial=serial, config=None, logger=logger)
        if out and "Success" in out:
            print("Sockstun uninstall issued (pm uninstall returned Success).")
        else:
            print(f"Sockstun uninstall output: {(out or '').strip()}")
        if installed_after:
            print("WARNING: Sockstun still present after uninstall attempt.")
        else:
            print("Sockstun not present after uninstall (or already absent).")
        if logger:
            logger.info("Sockstun uninstall output: %s", (out or "").strip())
            logger.info("Sockstun present after uninstall: %s", installed_after)
    except Exception as exc:
        print(f"Sockstun uninstall failed (ignored): {exc}")
        if logger:
            logger.info("Sockstun uninstall failed: %s", exc)


def _consume_one_proxy(proxy_list_path: Path, logger=None):
    if not proxy_list_path.exists():
        print(f"Proxy list not found at {proxy_list_path}")
        return
    lines = [ln for ln in proxy_list_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not lines:
        print("Proxy list is empty; nothing to consume.")
        return
    consumed = lines[0].strip()
    remaining = lines[1:]
    proxy_list_path.write_text("\n".join(remaining) + ("\n" if remaining else ""), encoding="utf-8")
    print(f"Consumed proxy: {consumed}")
    print(f"Remaining proxies: {len(remaining)}")
    if logger:
        logger.info("Consumed proxy: %s", consumed)
        logger.info("Remaining proxies count: %d", len(remaining))


def _clear_account_proxy(logger=None):
    account = load_current_account_record() or {}
    phone_key = account.get("phone_key")
    if not account or not phone_key:
        print("No current account; skipping account proxy clear.")
        return
    updates = {
        "proxy": {
            "raw": None,
            "host": None,
            "port": None,
            "username": None,
            "password": None,
        }
    }
    try:
        update_current_account(updates)
    except Exception:
        update_account_record(phone_key, updates)
    print("Cleared proxy info in current account.")
    if logger:
        logger.info("Cleared proxy info for current account")
