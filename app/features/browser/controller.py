from __future__ import annotations

from typing import Optional

from .config import BrowserConfig, load_browser_config
from .actions import (
    browser_setup,
    browser_search,
    browser_visit,
    browser_close_tabs,
    browser_launch_diagnostic,
)

# Thin orchestrator that delegates to action layer.


def browser_setup_controller(*, adb, serial: str | None, logger=None, config: BrowserConfig | None = None) -> bool:
    return browser_setup(adb=adb, serial=serial, logger=logger, config=config or load_browser_config())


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


def browser_launch_diagnostic_controller(*, adb, serial: str | None, logger=None, config: BrowserConfig | None = None) -> bool:
    return browser_launch_diagnostic(adb=adb, serial=serial, logger=logger, config=config or load_browser_config())
