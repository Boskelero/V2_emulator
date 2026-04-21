from __future__ import annotations

from gui.services.proxies_service import ProxyWriteResult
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


class DummyDataProvider(GUIDataProvider):
    """
    Dummy provider used by the first GUI template.

    Future integration should replace this class with a provider that reads from:
    - app.jobs.service (jobs/current job)
    - app.features.fivesim.storage (account/runtime/order JSON)
    - data/runtime and sessions folders
    - logs/app.log diagnostics stream
    """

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
            subtitle="GUI template with dummy data. CLI remains source of truth.",
            environment="Template Mode",
        )

    def get_dashboard(self) -> DashboardVM:
        return DashboardVM(
            stat_cards=[
                StatCardVM("Active Job", "job-8f5c1a2d", "Target 2 | Session both", "info"),
                StatCardVM("Completed", "2", "Current run completed", "success"),
                StatCardVM("Partial", "0", "MYTG/session pending", "warning"),
                StatCardVM("Failed", "0", "Cycle/account failures", "danger"),
                StatCardVM("Runtime Status", "1 running", "Template preserved", "info"),
                StatCardVM("Proxy Status", "10 loaded", "1 HTTP | 9 SOCKSTUN", "neutral"),
            ],
            recent_jobs=self.get_jobs(),
            recent_accounts=self.get_accounts(),
            runtime_summary=self.get_runtimes(),
            proxy_summary=self.get_proxies(),
            session_summary=self.get_sessions(),
        )

    def get_jobs(self) -> list[JobRowVM]:
        return [
            JobRowVM(
                job_id="8f5c1a2d",
                name="April Cycle",
                target=2,
                session_mode="both",
                completed=2,
                partial=0,
                failed=0,
                attempts=2,
                retries=0,
                status="done",
                stop_reason="target_reached",
                updated_at="2026-04-18 13:43",
            ),
            JobRowVM(
                job_id="4b2142e7",
                name="Recovery Batch",
                target=5,
                session_mode="both",
                completed=0,
                partial=1,
                failed=0,
                attempts=3,
                retries=3,
                status="paused",
                stop_reason="manual",
                updated_at="2026-04-18 11:18",
            ),
            JobRowVM(
                job_id="16d7f91c",
                name="Nightly",
                target=10,
                session_mode="pyrogram",
                completed=4,
                partial=2,
                failed=1,
                attempts=11,
                retries=6,
                status="running",
                stop_reason="-",
                updated_at="2026-04-18 10:02",
            ),
        ]

    def get_accounts(self) -> list[AccountRowVM]:
        return [
            AccountRowVM(
                phone_key="972541001111",
                state="COMPLETE",
                workflow_state="COMPLETE",
                partial_reason="-",
                runtime_name="LDPlayer_run_1713431301",
                telegram_status="logged_in",
                mytelegram_status="configured",
                session_build_mode="both",
                updated_at="2026-04-18 13:41",
            ),
            AccountRowVM(
                phone_key="972541001112",
                state="COMPLETE",
                workflow_state="COMPLETE",
                partial_reason="-",
                runtime_name="LDPlayer_run_1713431310",
                telegram_status="logged_in",
                mytelegram_status="configured",
                session_build_mode="both",
                updated_at="2026-04-18 13:43",
            ),
            AccountRowVM(
                phone_key="972541001113",
                state="MYTG_API_FORM_PENDING",
                workflow_state="STAGE2_PENDING",
                partial_reason="mytelegram_api_missing",
                runtime_name="LDPlayer_run_1713431322",
                telegram_status="logged_in",
                mytelegram_status="pending",
                session_build_mode="both",
                updated_at="2026-04-18 12:59",
            ),
            AccountRowVM(
                phone_key="972541001114",
                state="SESSION_PENDING",
                workflow_state="STAGE3_PENDING",
                partial_reason="session_not_generated",
                runtime_name="LDPlayer_run_1713431329",
                telegram_status="logged_in",
                mytelegram_status="configured",
                session_build_mode="telethon",
                updated_at="2026-04-18 12:44",
            ),
        ]

    def get_runtimes(self) -> list[RuntimeRowVM]:
        return [
            RuntimeRowVM(
                name="LDPlayer_template",
                role="template",
                state="stopped",
                adb_serial="-",
                adb_port="-",
                last_seen="2026-04-18 13:20",
            ),
            RuntimeRowVM(
                name="LDPlayer_run_1713431310",
                role="active_runtime",
                state="running",
                adb_serial="127.0.0.1:5555",
                adb_port="5555",
                last_seen="2026-04-18 13:43",
            ),
            RuntimeRowVM(
                name="LDPlayer_run_1713431329",
                role="preserved_runtime",
                state="running",
                adb_serial="127.0.0.1:62001",
                adb_port="62001",
                last_seen="2026-04-18 12:44",
            ),
        ]

    def get_proxies(self) -> list[ProxyRowVM]:
        return [
            ProxyRowVM(
                source="app/features/proxy/proxy-list.txt",
                total=10,
                available=8,
                consumed=2,
                status="healthy",
                last_check="2026-04-18 13:42",
            ),
            ProxyRowVM(
                source="app/features/proxy/http-proxy-list.txt",
                total=1,
                available=1,
                consumed=0,
                status="healthy",
                last_check="2026-04-18 13:10",
            ),
        ]

    def get_sessions(self) -> list[SessionRowVM]:
        return [
            SessionRowVM(
                phone_key="972541001111",
                session_mode="both",
                pyrogram="ready",
                telethon="ready",
                tdata="pending",
                state="COMPLETE",
                updated_at="2026-04-18 13:41",
            ),
            SessionRowVM(
                phone_key="972541001112",
                session_mode="both",
                pyrogram="ready",
                telethon="ready",
                tdata="pending",
                state="COMPLETE",
                updated_at="2026-04-18 13:43",
            ),
            SessionRowVM(
                phone_key="972541001114",
                session_mode="telethon",
                pyrogram="-",
                telethon="pending",
                tdata="-",
                state="SESSION_PENDING",
                updated_at="2026-04-18 12:44",
            ),
        ]

    def get_settings(self) -> list[SettingItemVM]:
        return [
            SettingItemVM(
                key="CLI Entrypoint",
                value="main.py",
                note="Keep unchanged. GUI is additive only.",
            ),
            SettingItemVM(
                key="Config File",
                value="config/settings.toml",
                note="Loaded via app.core.config.load_config()",
            ),
            SettingItemVM(
                key="Jobs Store",
                value="data/runtime/jobs.json",
                note="Created by app.jobs.service.JobService",
            ),
            SettingItemVM(
                key="Current Job Pointer",
                value="data/runtime/current_job.json",
                note="Tracks active job selection",
            ),
            SettingItemVM(
                key="Accounts Store",
                value="data/accounts/{active|success|failed}",
                note="Managed by app.features.fivesim.storage",
            ),
            SettingItemVM(
                key="Session Export Root",
                value="sessions/<phone_key>/",
                note="Written by app.features.session.exporter",
            ),
            SettingItemVM(
                key="Log File",
                value="logs/app.log",
                note="Configured in app.core.logging_config",
            ),
            SettingItemVM(
                key="Template Runtime",
                value="LDPlayer_template",
                note="Read from .env (LDPLAYER_TEMPLATE)",
            ),
        ]

    def get_logs(self) -> list[LogRowVM]:
        return [
            LogRowVM(
                timestamp="2026-04-18 13:43:05",
                level="INFO",
                source="automation.job_runner",
                message="Job 8f5c1a2d reached target (2).",
            ),
            LogRowVM(
                timestamp="2026-04-18 13:42:40",
                level="INFO",
                source="automation.cycle_runner",
                message="Final success account move to data/accounts/success.",
            ),
            LogRowVM(
                timestamp="2026-04-18 13:41:58",
                level="INFO",
                source="automation.telegram",
                message="Telegram ready: SMS code screen detected.",
            ),
            LogRowVM(
                timestamp="2026-04-18 13:41:32",
                level="WARNING",
                source="automation.proxy.setup",
                message="Proxy setup retry consumed one proxy before success.",
            ),
            LogRowVM(
                timestamp="2026-04-18 13:40:15",
                level="INFO",
                source="automation.diagnostics",
                message="Backends: ldplayer | Connected devices: 127.0.0.1:5555",
            ),
        ]

    def get_accounts_by_bucket(self) -> dict[str, list[AccountRowVM]]:
        grouped: dict[str, list[AccountRowVM]] = {"active": [], "success": [], "failed": []}
        for item in self.get_accounts():
            bucket = item.bucket if item.bucket in grouped else "active"
            grouped[bucket].append(item)
        return grouped

    def get_proxy_entries(self) -> list[ProxyRowVM]:
        return [
            ProxyRowVM(
                source="proxy-list.txt",
                total=0,
                available=0,
                consumed=0,
                status="valid",
                last_check="-",
                proxy_type="SOCKS5",
                host="eu.proxy-jet.io",
                port="2020",
                username="demo-user",
                raw_line="eu.proxy-jet.io:2020:demo-user:demo-pass",
                line_number=1,
                source_file="app/features/proxy/proxy-list.txt",
                note="-",
                pool="SOCKS5",
            )
        ]

    def add_proxies_from_text(self, text: str, pool_choice: str) -> ProxyWriteResult:
        return ProxyWriteResult(errors=["Dummy provider mode only."])

    def import_proxies_file(self, file_path: str, pool_choice: str) -> ProxyWriteResult:
        return ProxyWriteResult(errors=["Dummy provider mode only."])

    def delete_proxy_entry(self, proxy: ProxyRowVM) -> ProxyWriteResult:
        return ProxyWriteResult(errors=["Dummy provider mode only."])

    def get_proxy_pool_choices(self) -> list[str]:
        return ["SOCKS5 (proxy-list.txt)", "HTTP (http-proxy-list.txt)"]

    def get_proxy_pool_meta(self) -> list[dict[str, str]]:
        return [
            {
                "pool": "SOCKS5",
                "label": "SOCKS5 (proxy-list.txt)",
                "source_file": "app/features/proxy/proxy-list.txt",
                "source_name": "proxy-list.txt",
                "expected_format": "host:port OR host:port:user:pass",
                "auth_mode": "optional",
            },
            {
                "pool": "HTTP",
                "label": "HTTP (http-proxy-list.txt)",
                "source_file": "app/features/proxy/http-proxy-list.txt",
                "source_name": "http-proxy-list.txt",
                "expected_format": "host:port:user:pass",
                "auth_mode": "required",
            },
        ]

    def get_proxy_pool_info(self, pool_choice: str) -> dict[str, str]:
        token = str(pool_choice or "").upper()
        if "HTTP" in token:
            return self.get_proxy_pool_meta()[1]
        return self.get_proxy_pool_meta()[0]
