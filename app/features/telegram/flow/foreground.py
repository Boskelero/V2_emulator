from __future__ import annotations

from app.features.telegram.config import load_telegram_config


def _ensure_telegram_foreground(
    *,
    adb,
    serial: str | None,
    logger=None,
    backend=None,
    instance_name: str | None = None,
    package: str | None = None,
) -> bool:
    if not serial:
        return False

    resolved_package = (
        (package or load_telegram_config().package or "org.telegram.messenger")
        .strip()
    )
    launcher = _resolve_launcher_activity(resolved_package)

    if _is_package_visible_in_dump(adb=adb, serial=serial, package=resolved_package):
        return True

    try:
        adb.shell(f"am start -W -n {launcher}", device=serial, timeout=12)
        if logger:
            logger.info(
                "telegram_foreground am_start package=%s launcher=%s",
                resolved_package,
                launcher,
            )
    except Exception as exc:
        if logger:
            logger.debug("telegram_foreground am_start failed: %s", exc)

    if _is_package_visible_in_dump(adb=adb, serial=serial, package=resolved_package):
        return True

    try:
        adb.shell(
            f"monkey -p {resolved_package} -c android.intent.category.LAUNCHER 1",
            device=serial,
            timeout=12,
        )
        if logger:
            logger.info("telegram_foreground monkey package=%s", resolved_package)
    except Exception as exc:
        if logger:
            logger.debug("telegram_foreground monkey failed: %s", exc)

    if _is_package_visible_in_dump(adb=adb, serial=serial, package=resolved_package):
        return True

    if backend and instance_name:
        try:
            ok, msg = backend.run_app_via_console(instance_name, resolved_package)
            if logger:
                logger.info(
                    "telegram_foreground ldconsole_runapp package=%s ok=%s msg=%s",
                    resolved_package,
                    ok,
                    msg,
                )
        except Exception as exc:
            if logger:
                logger.debug("telegram_foreground ldconsole_runapp failed: %s", exc)

    return _is_package_visible_in_dump(adb=adb, serial=serial, package=resolved_package)


def _resolve_launcher_activity(package: str) -> str:
    cfg = load_telegram_config()
    if cfg.launcher_activity and "/" in cfg.launcher_activity:
        return cfg.launcher_activity
    return f"{package}/.DefaultIcon"


def _is_package_visible_in_dump(*, adb, serial: str, package: str) -> bool:
    try:
        adb.shell("uiautomator dump /sdcard/tg_foreground_check.xml", device=serial, timeout=8)
        xml = adb.shell("cat /sdcard/tg_foreground_check.xml", device=serial, timeout=8) or ""
        return package in xml
    except Exception:
        return False
