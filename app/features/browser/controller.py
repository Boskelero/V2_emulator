from __future__ import annotations

from typing import Optional

from .config import BrowserConfig, load_browser_config
from .actions import (
    browser_setup,
    browser_search,
    browser_visit,
    browser_close_tabs,
    browser_warmup,
    browser_launch_diagnostic,
)
from .actions.state_store import mark_browser_configured

# Thin orchestrator that delegates to action layer.


def browser_setup_controller(
    *,
    adb,
    serial: str | None,
    logger=None,
    config: BrowserConfig | None = None,
    emulator_name: str | None = None,
) -> bool:
    ok = browser_setup(adb=adb, serial=serial, logger=logger, config=config or load_browser_config())
    state_key = (emulator_name or serial or "").strip()
    if ok and state_key:
        try:
            mark_browser_configured(state_key, logger=logger)
            if logger:
                logger.info("Browser setup state persisted emulator=%s configured=true", state_key)
        except Exception as exc:
            if logger:
                logger.warning("Failed to persist browser setup state emulator=%s error=%s", state_key, exc)
    return ok


def browser_search_controller(
    query: Optional[str] = None,
    *,
    adb,
    serial: str | None,
    logger=None,
    config: BrowserConfig | None = None,
) -> bool:
    return browser_search(query=query, adb=adb, serial=serial, logger=logger, config=config or load_browser_config())


def browser_visit_controller(
    url: str,
    *,
    adb,
    serial: str | None,
    logger=None,
    config: BrowserConfig | None = None,
) -> bool:
    return browser_visit(url, adb=adb, serial=serial, logger=logger, config=config or load_browser_config())


def browser_close_tabs_controller(*, adb, serial: str | None, logger=None, config: BrowserConfig | None = None) -> bool:
    return browser_close_tabs(adb=adb, serial=serial, logger=logger, config=config or load_browser_config())


def browser_warmup_controller(
    *,
    adb,
    serial: str | None,
    logger=None,
    config: BrowserConfig | None = None,
    emulator_name: str | None = None,
) -> bool:
    return browser_warmup(
        adb=adb,
        serial=serial,
        logger=logger,
        config=config or load_browser_config(),
        emulator_name=emulator_name,
    )


def browser_launch_diagnostic_controller(*, adb, serial: str | None, logger=None, config: BrowserConfig | None = None) -> bool:
    return browser_launch_diagnostic(adb=adb, serial=serial, logger=logger, config=config or load_browser_config())
