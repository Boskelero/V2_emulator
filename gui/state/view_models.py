from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from typing import Protocol


@dataclass(frozen=True)
class NavItem:
    route: str
    label: str


@dataclass(frozen=True)
class HeaderContext:
    title: str
    subtitle: str
    environment: str


@dataclass(frozen=True)
class StatCardVM:
    title: str
    value: str
    subtitle: str = ""
    tone: str = "neutral"


@dataclass(frozen=True)
class TableColumnVM:
    key: str
    title: str
    width: int = 120
    anchor: str = "w"


@dataclass(frozen=True)
class JobRowVM:
    job_id: str
    name: str
    target: int
    session_mode: str
    completed: int
    partial: int
    failed: int
    attempts: int
    retries: int
    status: str
    stop_reason: str
    updated_at: str
    phase: str = "-"
    raw_status: str = "-"
    raw_stop_reason: str = "-"
    created_at: str = "-"
    is_current: bool = False
    max_attempts: int = 6


@dataclass(frozen=True)
class AccountRowVM:
    phone_key: str
    state: str
    workflow_state: str
    partial_reason: str
    runtime_name: str
    telegram_status: str
    mytelegram_status: str
    session_build_mode: str
    updated_at: str
    bucket: str = "active"
    country: str = "-"
    operator: str = "-"
    status: str = "-"
    api_configured: str = "no"
    created_at: str = "-"
    source_path: str = "-"


@dataclass(frozen=True)
class RuntimeRowVM:
    name: str
    role: str
    state: str
    adb_serial: str
    adb_port: str
    last_seen: str
    verified_ip: str = "-"
    host_ip: str = "-"
    browser_state: str = "-"
    session_presence: str = "-"
    source_path: str = "-"


@dataclass(frozen=True)
class ProxyRowVM:
    source: str
    total: int
    available: int
    consumed: int
    status: str
    last_check: str
    proxy_type: str = "-"
    host: str = "-"
    port: str = "-"
    username: str = "-"
    raw_line: str = "-"
    line_number: int = 0
    source_file: str = "-"
    note: str = "-"
    pool: str = "SOCKS5"


@dataclass(frozen=True)
class SessionRowVM:
    phone_key: str
    session_mode: str
    pyrogram: str
    telethon: str
    tdata: str
    state: str
    updated_at: str
    export_path: str = "-"
    created_at: str = "-"
    phone_number: str = "-"
    source_path: str = "-"


@dataclass(frozen=True)
class LogRowVM:
    timestamp: str
    level: str
    source: str
    message: str


@dataclass(frozen=True)
class SettingItemVM:
    key: str
    value: str
    note: str = ""


@dataclass(frozen=True)
class DashboardVM:
    stat_cards: list[StatCardVM]
    recent_jobs: list[JobRowVM]
    recent_accounts: list[AccountRowVM]
    runtime_summary: list[RuntimeRowVM]
    proxy_summary: list[ProxyRowVM]
    session_summary: list[SessionRowVM]


class GUIDataProvider(Protocol):
    def get_nav_items(self) -> list[NavItem]:
        ...

    def get_header_context(self) -> HeaderContext:
        ...

    def get_dashboard(self) -> DashboardVM:
        ...

    def get_jobs(self) -> list[JobRowVM]:
        ...

    def get_accounts(self) -> list[AccountRowVM]:
        ...

    def get_runtimes(self) -> list[RuntimeRowVM]:
        ...

    def get_proxies(self) -> list[ProxyRowVM]:
        ...

    def get_sessions(self) -> list[SessionRowVM]:
        ...

    def get_settings(self) -> list[SettingItemVM]:
        ...

    def get_logs(self) -> list[LogRowVM]:
        ...

    def get_accounts_by_bucket(self) -> dict[str, list[AccountRowVM]]:
        ...

    def get_proxy_entries(self) -> list[ProxyRowVM]:
        ...

    def add_proxies_from_text(self, text: str, pool_choice: str) -> Any:
        ...

    def import_proxies_file(self, file_path: str, pool_choice: str) -> Any:
        ...

    def delete_proxy_entry(self, proxy: ProxyRowVM) -> Any:
        ...

    def get_proxy_pool_choices(self) -> list[str]:
        ...

    def get_proxy_pool_meta(self) -> list[dict[str, str]]:
        ...

    def get_proxy_pool_info(self, pool_choice: str) -> dict[str, str]:
        ...
