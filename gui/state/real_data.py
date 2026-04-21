from __future__ import annotations

from datetime import datetime
from typing import Any

from gui.services.accounts_service import AccountsDataService
from gui.services.jobs_service import JobsDataService
from gui.services.logs_service import LogsDataService
from gui.services.proxies_service import ProxiesDataService, ProxyWriteResult
from gui.services.runtimes_service import RuntimesDataService
from gui.services.sessions_service import SessionsDataService
from gui.services.settings_service import SettingsDataService
from gui.state.view_models import (
    AccountRowVM,
    DashboardVM,
    GUIDataProvider,
    HeaderContext,
    JobRowVM,
    LogRowVM,
    NavItem,
    ProxyRowVM,
    RuntimeRowVM,
    SessionRowVM,
    SettingItemVM,
    StatCardVM,
)


class RealDataProvider(GUIDataProvider):
    def __init__(self):
        self.jobs_service = JobsDataService()
        self.accounts_service = AccountsDataService()
        self.proxies_service = ProxiesDataService()
        self.sessions_service = SessionsDataService()
        self.runtimes_service = RuntimesDataService()
        self.logs_service = LogsDataService()
        self.settings_service = SettingsDataService()

    def get_nav_items(self) -> list[NavItem]:
        return [
            NavItem("dashboard", "Dashboard"),
            NavItem("jobs", "Jobs"),
            NavItem("accounts", "Accounts"),
            NavItem("proxies", "Proxies"),
            NavItem("fivesim", "5sim"),
            NavItem("sessions", "Sessions"),
            NavItem("runtimes", "Runtimes"),
            NavItem("settings", "Settings"),
            NavItem("logs", "Logs"),
        ]

    def get_header_context(self) -> HeaderContext:
        return HeaderContext(
            title="Automation Control Panel",
            subtitle="Live local data view. CLI remains the source of truth.",
            environment="Live Data Mode",
        )

    def get_dashboard(self) -> DashboardVM:
        jobs = self.get_jobs()
        accounts_grouped = self.get_accounts_by_bucket()
        runtime_rows = self.get_runtimes()
        session_rows = self.get_sessions()
        proxy_summary = self.get_proxies()
        logs = self.get_logs()

        job_stats = self.jobs_service.stats()
        account_counts = {
            "active": len(accounts_grouped.get("active", [])),
            "success": len(accounts_grouped.get("success", [])),
            "failed": len(accounts_grouped.get("failed", [])),
        }
        total_proxies = sum(item.total for item in proxy_summary)
        latest_activity = logs[0].timestamp if logs else "-"

        stat_cards = [
            StatCardVM("Total Jobs", str(job_stats.get("total", 0)), "All jobs from jobs.json", "info"),
            StatCardVM(
                "Running/Pending/Done",
                f"{job_stats.get('running', 0)}/{job_stats.get('pending', 0)}/{job_stats.get('done', 0)}",
                "Current job status split",
                "neutral",
            ),
            StatCardVM(
                "Accounts A/S/F",
                f"{account_counts['active']}/{account_counts['success']}/{account_counts['failed']}",
                "Active, success, failed folders",
                "info",
            ),
            StatCardVM("Proxies Available", str(total_proxies), "Across SOCKS5/HTTP files", "success"),
            StatCardVM("Exported Sessions", str(len(session_rows)), "Detected under sessions/", "success"),
            StatCardVM("Latest Activity", latest_activity, "Most recent log timestamp", "warning"),
        ]

        # Keep table size manageable.
        recent_jobs = jobs[:8]
        recent_accounts = (
            accounts_grouped.get("active", [])
            + accounts_grouped.get("success", [])
            + accounts_grouped.get("failed", [])
        )
        recent_accounts = sorted(
            recent_accounts,
            key=lambda row: _sort_dt(row.updated_at),
            reverse=True,
        )[:8]

        return DashboardVM(
            stat_cards=stat_cards,
            recent_jobs=recent_jobs,
            recent_accounts=recent_accounts,
            runtime_summary=runtime_rows[:5],
            proxy_summary=proxy_summary,
            session_summary=session_rows[:5],
        )

    def get_jobs(self) -> list[JobRowVM]:
        rows = self.jobs_service.load_jobs()
        out: list[JobRowVM] = []
        for row in rows:
            job_id = row["job_id"]
            if row.get("is_current"):
                job_id = f"{job_id} *"
            out.append(
                JobRowVM(
                    job_id=job_id,
                    name=row["name"],
                    target=row["target_count"],
                    session_mode=row["session_type"],
                    completed=row["completed_count"],
                    partial=row["partial_count"],
                    failed=row["failed_count"],
                    attempts=row["attempts_count"],
                    retries=int(row.get("failed_attempts_count") or row.get("retries_count") or 0),
                    status=str(row.get("ui_status") or row["status"]),
                    stop_reason=row["stop_reason"],
                    updated_at=row["updated_at"],
                    phase=str(row.get("phase_label") or "-"),
                    raw_status=str(row.get("status") or "-"),
                    raw_stop_reason=str(row.get("stop_reason") or "-"),
                    created_at=row["created_at"],
                    is_current=bool(row.get("is_current")),
                    max_attempts=int(row.get("max_attempts") or 6),
                )
            )
        return out

    def get_accounts(self) -> list[AccountRowVM]:
        rows = self.accounts_service.load_all_accounts()
        return [self._map_account_row(row) for row in rows]

    def get_accounts_by_bucket(self) -> dict[str, list[AccountRowVM]]:
        grouped_raw = self.accounts_service.load_accounts_by_bucket()
        grouped: dict[str, list[AccountRowVM]] = {}
        for bucket, rows in grouped_raw.items():
            grouped[bucket] = [self._map_account_row(row) for row in rows]
        for bucket in ("active", "success", "failed"):
            grouped.setdefault(bucket, [])
        return grouped

    def get_proxies(self) -> list[ProxyRowVM]:
        summary_rows = self.proxies_service.pool_summary()
        out: list[ProxyRowVM] = []
        for row in summary_rows:
            out.append(
                ProxyRowVM(
                    source=row["label"],
                    total=row["total"],
                    available=row["available"],
                    consumed=row["consumed"],
                    status=row["status"],
                    last_check="-",
                    pool=row["pool"],
                    source_file=row["source_file"],
                    proxy_type=row["pool"],
                )
            )
        return out

    def get_proxy_entries(self) -> list[ProxyRowVM]:
        rows = self.proxies_service.load_entries()
        out: list[ProxyRowVM] = []
        for row in rows:
            out.append(
                ProxyRowVM(
                    source=row["source_name"],
                    total=0,
                    available=0,
                    consumed=0,
                    status=row["status"],
                    last_check="-",
                    proxy_type=row["proxy_type"],
                    host=row["host"] or "-",
                    port=row["port"] or "-",
                    username=row["username"] or "-",
                    raw_line=row["raw_line"],
                    line_number=int(row["line_number"]),
                    source_file=row["source_file"],
                    note=row["note"],
                    pool=row["pool"],
                )
            )
        return out

    def add_proxies_from_text(self, text: str, pool_choice: str) -> ProxyWriteResult:
        return self.proxies_service.add_from_text(text=text, pool_choice=pool_choice)

    def import_proxies_file(self, file_path: str, pool_choice: str) -> ProxyWriteResult:
        return self.proxies_service.import_file(file_path=file_path, pool_choice=pool_choice)

    def delete_proxy_entry(self, proxy: ProxyRowVM) -> ProxyWriteResult:
        return self.proxies_service.delete_entry(
            pool_key=proxy.pool,
            line_number=int(proxy.line_number),
            raw_line=proxy.raw_line,
        )

    def get_proxy_pool_choices(self) -> list[str]:
        return self.proxies_service.pool_choices()

    def get_proxy_pool_meta(self) -> list[dict[str, str]]:
        return self.proxies_service.pool_specs()

    def get_proxy_pool_info(self, pool_choice: str) -> dict[str, str]:
        return self.proxies_service.pool_info(pool_choice)

    def get_sessions(self) -> list[SessionRowVM]:
        rows = self.sessions_service.load_sessions()
        out: list[SessionRowVM] = []
        for row in rows:
            out.append(
                SessionRowVM(
                    phone_key=row["phone_key"],
                    session_mode=row["session_mode"],
                    pyrogram=row["pyrogram"],
                    telethon=row["telethon"],
                    tdata=row["tdata"],
                    state=row["account_state"],
                    updated_at=row["created_at"],
                    export_path=row["export_path"],
                    created_at=row["created_at"],
                    phone_number=row["phone_number"],
                    source_path=row["export_path"],
                )
            )
        return out

    def get_runtimes(self) -> list[RuntimeRowVM]:
        rows = self.runtimes_service.load_runtimes()
        out: list[RuntimeRowVM] = []
        for row in rows:
            out.append(
                RuntimeRowVM(
                    name=row["name"],
                    role=row["role"],
                    state=row["state"],
                    adb_serial="-",
                    adb_port="-",
                    last_seen=row["last_seen"],
                    verified_ip=row["verified_ip"],
                    host_ip=row["host_ip"],
                    browser_state=row["browser_state"],
                    session_presence=row["session_presence"],
                    source_path=row["source_path"],
                )
            )
        return out

    def get_logs(self) -> list[LogRowVM]:
        rows = self.logs_service.load_recent(limit=300)
        return [
            LogRowVM(
                timestamp=row["timestamp"],
                level=row["level"],
                source=row["source"],
                message=row["message"],
            )
            for row in rows
        ]

    def get_settings(self) -> list[SettingItemVM]:
        rows = self.settings_service.load_settings()
        return [SettingItemVM(key=row["key"], value=row["value"], note=row.get("note", "")) for row in rows]

    def _map_account_row(self, row: dict[str, Any]) -> AccountRowVM:
        return AccountRowVM(
            phone_key=row["phone_key"],
            state=row["state"],
            workflow_state=str(row.get("workflow_state") or "-"),
            partial_reason=str(row.get("partial_reason") or "-"),
            runtime_name=row["runtime_name"],
            telegram_status=row["telegram_status"],
            mytelegram_status=row["mytelegram_status"],
            session_build_mode=row["session_type"],
            updated_at=row["updated_at"],
            bucket=row["bucket"],
            country=row["country"],
            operator=row["operator"],
            status=row["status"],
            api_configured=row["api_configured"],
            created_at=row["created_at"],
            source_path=row["source_path"],
        )


def _sort_dt(value: str) -> datetime:
    if not value or value == "-":
        return datetime.min
    text = value.replace(" UTC", "")
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
    except Exception:
        return datetime.min
