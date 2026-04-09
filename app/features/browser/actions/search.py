from __future__ import annotations

from typing import Optional

from app.features.browser.config import BrowserConfig, load_browser_config


def browser_search(
    query: Optional[str] = None,
    *,
    adb,
    serial: str | None,
    logger=None,
    config: BrowserConfig | None = None,
) -> bool:
    """Placeholder: would open Chrome and perform a search; currently prints only."""
    cfg = config or load_browser_config()
    q = query or "example search"
    if not adb or not serial:
        print("No ADB device available; cannot run search.")
        return False
    msg = f"[browser] search stub -> {cfg.start_url} | query='{q}'"
    print(msg)
    if logger:
        logger.info(msg)
    return True
