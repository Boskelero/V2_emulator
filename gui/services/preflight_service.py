from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.features.fivesim.config import load_fivesim_config
from app.features.fivesim.service import FiveSimService
from gui.services.fivesim_service import FiveSimDataService
from gui.services.job_control_service import ALLOWED_SESSION_TYPES, JobControlService
from gui.services.proxies_service import ProxiesDataService
from gui.services.setup_readiness_service import SetupReadinessService


@dataclass(frozen=True)
class PreflightReport:
    ready: bool
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)


class PreflightService:
    def __init__(self, job_control: JobControlService | None = None):
        self.job_control = job_control or JobControlService()
        self.proxies = ProxiesDataService()
        self.fivesim = FiveSimDataService()
        self.setup_readiness = SetupReadinessService()

    def run(self, *, job_id: str | None = None) -> PreflightReport:
        blockers: list[str] = []
        warnings: list[str] = []
        checks: list[str] = []

        setup_report = self.setup_readiness.run()
        if setup_report.ready:
            checks.append("Setup readiness: ready.")
        else:
            blockers.extend(setup_report.blockers)
        warnings.extend(setup_report.warnings)

        if self.job_control.is_running():
            blockers.append("Another job is already running.")
        else:
            checks.append("No running job detected.")

        candidate = None
        if job_id:
            candidate = self.job_control.job_by_id(job_id)
            if not candidate:
                blockers.append("Selected job was not found.")
        if not candidate:
            candidate = self.job_control.active_job()

        if not candidate:
            blockers.append("No active job selected.")
        else:
            checks.append(f"Active job: {candidate.id}")
            if int(getattr(candidate, "target_count", 0)) < 1:
                blockers.append("Active job target count must be at least 1.")
            else:
                checks.append(f"Target count: {candidate.target_count}")
            session_type = str(getattr(candidate, "session_type", "both") or "both").lower()
            if session_type not in ALLOWED_SESSION_TYPES:
                blockers.append(f"Unsupported session type: {session_type}")
            else:
                checks.append(f"Session type: {session_type}")

        valid_socks = self._count_valid_pool("SOCKS5")
        if valid_socks <= 0:
            blockers.append("No valid SOCKS5 proxies available.")
        else:
            checks.append(f"SOCKS5 proxies: {valid_socks}")

        valid_http = self._count_valid_pool("HTTP")
        if valid_http <= 0:
            blockers.append("No valid HTTP proxies available.")
        else:
            checks.append(f"HTTP proxies: {valid_http}")

        cfg = load_fivesim_config()
        if not str(cfg.api_key or "").strip():
            blockers.append("5sim API key is missing.")
        else:
            checks.append("5sim API key is configured.")
            try:
                balance = FiveSimService(cfg).get_balance()
                if balance is None:
                    warnings.append("5sim connection succeeded but balance value was empty.")
                else:
                    checks.append(f"5sim balance check OK: {balance}")
            except Exception as exc:
                blockers.append(f"5sim connection failed: {exc}")

        country_guard = self.fivesim.country_proxy_guard_report_from_config(
            require_http=self._workflow_requires_http_proxy()
        )
        if country_guard.ready:
            if country_guard.requires_http:
                checks.append(
                    "Country-proxy match OK: "
                    f"{country_guard.selected_country} ({country_guard.expected_proxy_code}) "
                    f"SOCKS5={country_guard.socks5_matches} HTTP={country_guard.http_matches}"
                )
            else:
                checks.append(
                    "Country-proxy match OK: "
                    f"{country_guard.selected_country} ({country_guard.expected_proxy_code}) "
                    f"SOCKS5={country_guard.socks5_matches}"
                )
        else:
            blockers.extend(country_guard.blockers)

        ready = len(blockers) == 0
        return PreflightReport(
            ready=ready,
            blockers=blockers,
            warnings=warnings,
            checks=checks,
        )

    def _workflow_requires_http_proxy(self) -> bool:
        # Current cycle flow always executes proxied my.telegram browser phase.
        return True

    def _count_valid_pool(self, pool_name: str) -> int:
        pool_key = str(pool_name or "").upper()
        entries = self.proxies.load_entries()
        count = 0
        for row in entries:
            row_pool = str(row.get("pool") or "").upper()
            status = str(row.get("status") or "").lower()
            if row_pool == pool_key and status == "valid":
                count += 1
        return count
