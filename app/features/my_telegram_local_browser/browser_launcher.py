from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

PLAYWRIGHT_INSTALL_HINT = (
    "Playwright is not installed in the current venv.\n"
    "Run:\n"
    "  pip install playwright\n"
    "  playwright install"
)


@dataclass
class LocalBrowserSession:
    playwright: Any
    browser: Any
    context: Any
    page: Any
    channel: str


def check_local_browser_dependencies(*, logger=None) -> tuple[bool, Optional[str]]:
    """
    Preflight check:
    - Playwright import availability
    - At least one launchable Chromium channel (msedge/chrome/chromium)
    """
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # pragma: no cover - env-specific
        if logger:
            logger.error("playwright import failed: %s", exc)
        return False, "playwright_not_installed:run_pip_install"

    launch_errors: list[str] = []
    try:
        with sync_playwright() as pw:
            for channel in ("msedge", "chrome", None):
                try:
                    kwargs = {"headless": True}
                    if channel:
                        kwargs["channel"] = channel
                    browser = pw.chromium.launch(**kwargs)
                    browser.close()
                    return True, None
                except Exception as exc:  # pragma: no cover - env-specific
                    launch_errors.append(f"{channel or 'chromium'}:{exc}")
    except Exception as exc:  # pragma: no cover - env-specific
        err = str(exc).lower()
        if logger:
            logger.error("playwright runtime init failed: %s", exc)
        if "sync api inside the asyncio loop" in err:
            return False, "playwright_sync_api_loop_conflict"
        return False, "playwright_runtime_unavailable:run_playwright_install"

    if logger:
        logger.error("playwright preflight launch failed: %s", launch_errors)
    if any("sync api inside the asyncio loop" in err.lower() for err in launch_errors):
        return False, "playwright_sync_api_loop_conflict"
    return False, "playwright_browser_runtime_missing:run_playwright_install"


def launch_mytelegram_browser(
    *,
    logger=None,
    url: str = "https://my.telegram.org",
    storage_state_path: str | Path | None = None,
    proxy_config: dict[str, Any] | None = None,
    headless: bool = False,
) -> tuple[Optional[LocalBrowserSession], Optional[str]]:
    """
    Launch a real local desktop Chromium browser window (Edge/Chrome preferred)
    and open my.telegram.org.
    """
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # pragma: no cover - env-specific
        if logger:
            logger.error("local browser launch failed: playwright unavailable (%s)", exc)
        return None, "playwright_not_installed:run_pip_install"

    pw = sync_playwright().start()
    browser = None
    launch_errors: list[str] = []
    selected_channel = "chromium"

    for channel in ("msedge", "chrome", None):
        try:
            launch_kwargs: dict[str, Any] = {"headless": headless}
            if channel:
                launch_kwargs["channel"] = channel
            if proxy_config:
                launch_kwargs["proxy"] = proxy_config
            browser = pw.chromium.launch(**launch_kwargs)
            selected_channel = channel or "chromium"
            break
        except Exception as exc:  # pragma: no cover - env-specific
            launch_errors.append(f"{channel or 'chromium'}:{exc}")

    if browser is None:
        pw.stop()
        if logger:
            logger.error("local browser launch failed for all channels: %s", launch_errors)
        if any("executable doesn't exist" in err.lower() or "playwright install" in err.lower() for err in launch_errors):
            return None, "playwright_browser_runtime_missing:run_playwright_install"
        return None, "local_browser_launch_failed"

    context_kwargs: dict[str, Any] = {"viewport": {"width": 1400, "height": 980}}
    if storage_state_path:
        state_path = Path(storage_state_path)
        if state_path.exists():
            context_kwargs["storage_state"] = str(state_path)
            if logger:
                logger.info("local browser using storage state: %s", state_path)
    context = browser.new_context(**context_kwargs)
    page = context.new_page()
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45_000)
    except Exception as exc:
        try:
            context.close()
            browser.close()
            pw.stop()
        except Exception:
            pass
        if logger:
            logger.error("local browser navigate failed: %s", exc)
        return None, "mytelegram_open_failed"

    if logger:
        logger.info(
            "local browser opened channel=%s url=%s headless=%s proxy_enabled=%s",
            selected_channel,
            url,
            headless,
            bool(proxy_config),
        )
    return LocalBrowserSession(playwright=pw, browser=browser, context=context, page=page, channel=selected_channel), None


def close_mytelegram_browser(session: LocalBrowserSession | None, logger=None) -> None:
    if not session:
        return
    try:
        session.context.close()
    except Exception:
        pass
    try:
        session.browser.close()
    except Exception:
        pass
    try:
        session.playwright.stop()
    except Exception:
        pass
    if logger:
        logger.info("local browser closed")
