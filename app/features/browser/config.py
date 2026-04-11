from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class BrowserConfig:
    """
    Placeholder config for browser automation.

    Attributes are minimal for now; expand when real automation is added.
    """

    browser_package: str = "com.android.chrome"
    launch_activity: str = "com.google.android.apps.chrome.Main"
    start_url: str = "https://www.google.com/"
    first_run_tap: tuple[int, int] = (550, 1595)  # "Use without an account" button
    more_button_tap: tuple[int, int] = (875, 1800)  # "More" button
    turn_it_on_tap: tuple[int, int] = (850, 1800)  # "Turn it on" button
    approval_button_tap: tuple[int, int] = (650, 1800)  # "Approval" button
    tab_switcher_tap: tuple[int, int] = (860, 150)  # Tab counter button (opens tab switcher)
    new_tab_tap: tuple[int, int] = (230, 165)  # "New tab" in tab switcher
    address_bar_tap: tuple[int, int] = (500, 595)  # Search field on Chrome home/new-tab
    google_read_more_tap: tuple[int, int] = (500, 1700)  # Google consent: Read more
    google_accept_all_tap: tuple[int, int] = (500, 1500)  # Google consent: Accept all
    search_field_tap: tuple[int, int] = (300, 860)  # Google search input on home/results
    search_keywords: tuple[str, ...] = ("openai", "python tutorial", "latest tech news", "best restaurants", "weather today")
    launch_wait_seconds: float = 15.0  # wait after launch before tapping
    step_pause_seconds: float = 5.0  # delay between onboarding taps
    config_source: Optional[Path] = None


def load_browser_config(path: Path | None = None) -> BrowserConfig:
    """
    Return a BrowserConfig.

    Currently returns defaults only; hook up to TOML/ENV later when needed.
    """
    return BrowserConfig(config_source=path)
