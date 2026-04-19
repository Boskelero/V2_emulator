from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from gui.services.setup_actions_service import SetupActionsService
from gui.services.setup_readiness_service import SetupReadinessService
from gui.state.view_models import GUIDataProvider, TableColumnVM
from gui.theme import APP_COLORS, FONT_FAMILY
from gui.utils.ui_actions import copy_to_clipboard
from gui.widgets.action_bar import ActionBar
from gui.widgets.stat_card import StatCard
from gui.widgets.status_badge import StatusBadge, tone_for_status
from gui.widgets.table_panel import TablePanel


class DashboardView(tk.Frame):
    def __init__(self, parent: tk.Widget, data_provider: GUIDataProvider):
        super().__init__(parent, bg=APP_COLORS["bg"])
        self.data_provider = data_provider
        self.setup_readiness = SetupReadinessService()
        self.setup_actions = SetupActionsService()

        self.action_bar = ActionBar(
            self,
            title="Workflow Controls",
            note="Live dashboard metrics. Future control hooks remain disabled for safety.",
            actions=["Refresh", "Copy Selected Job ID", "Run Active Job (Next Phase)", "Run Single Cycle (Next Phase)"],
            action_map={
                "Refresh": self.refresh,
                "Copy Selected Job ID": self._copy_selected_job_id,
            },
            enabled_actions={"Refresh", "Copy Selected Job ID"},
            enabled=True,
        )
        self.action_bar.pack(fill="x", pady=(0, 10))

        self.setup_panel = tk.Frame(
            self,
            bg=APP_COLORS["panel"],
            highlightthickness=1,
            highlightbackground=APP_COLORS["border"],
            padx=10,
            pady=8,
        )
        self.setup_panel.pack(fill="x", pady=(0, 10))

        setup_head = tk.Frame(self.setup_panel, bg=APP_COLORS["panel"])
        setup_head.pack(fill="x")
        tk.Label(
            setup_head,
            text="Setup Readiness",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["text"],
            font=(FONT_FAMILY, 10, "bold"),
            anchor="w",
        ).pack(side="left")
        self.setup_status_badge = tk.Label(
            setup_head,
            text="checking",
            bg=APP_COLORS["panel_alt"],
            fg=APP_COLORS["muted"],
            padx=8,
            pady=2,
            font=(FONT_FAMILY, 8, "bold"),
        )
        self.setup_status_badge.pack(side="right")
        self.create_template_btn = ttk.Button(
            setup_head,
            text="Create Template",
            style="Secondary.TButton",
            command=self._on_create_template,
        )
        self.create_template_btn.pack(side="right", padx=(0, 8))

        self.setup_status_text = tk.Label(
            self.setup_panel,
            text="-",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["muted"],
            font=(FONT_FAMILY, 9),
            anchor="w",
            justify="left",
            wraplength=1000,
        )
        self.setup_status_text.pack(fill="x", pady=(6, 0))

        self.cards_frame = tk.Frame(self, bg=APP_COLORS["bg"])
        self.cards_frame.pack(fill="x")

        tables_wrap = tk.Frame(self, bg=APP_COLORS["bg"])
        tables_wrap.pack(fill="both", expand=True, pady=(12, 8))
        tables_wrap.grid_columnconfigure(0, weight=1)
        tables_wrap.grid_columnconfigure(1, weight=1)
        tables_wrap.grid_rowconfigure(0, weight=1)

        job_columns = [
            TableColumnVM("job_id", "Job"),
            TableColumnVM("name", "Name", 140),
            TableColumnVM("target", "Target", 70, "center"),
            TableColumnVM("session_mode", "Session", 90, "center"),
            TableColumnVM("completed", "Completed", 80, "center"),
            TableColumnVM("partial", "Partial", 70, "center"),
            TableColumnVM("failed", "Failed", 70, "center"),
            TableColumnVM("status", "Status", 90, "center"),
            TableColumnVM("stop_reason", "Stop", 110),
        ]
        account_columns = [
            TableColumnVM("phone_key", "Phone"),
            TableColumnVM("state", "State", 140),
            TableColumnVM("runtime_name", "Runtime", 170),
            TableColumnVM("telegram_status", "Telegram", 95, "center"),
            TableColumnVM("mytelegram_status", "MyTelegram", 105, "center"),
            TableColumnVM("session_build_mode", "Session Mode", 100, "center"),
            TableColumnVM("updated_at", "Updated", 120),
        ]

        self.jobs_table = TablePanel(tables_wrap, "Recent Jobs", columns=job_columns, height=7)
        self.jobs_table.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        self.accounts_table = TablePanel(tables_wrap, "Recent Accounts", columns=account_columns, height=7)
        self.accounts_table.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        self.summary_frame = tk.Frame(self, bg=APP_COLORS["bg"])
        self.summary_frame.pack(fill="x", pady=(10, 0))

        self.runtime_panel = _SummaryPanel(self.summary_frame, "Runtime Summary")
        self.runtime_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        self.proxy_panel = _SummaryPanel(self.summary_frame, "Proxy Summary")
        self.proxy_panel.grid(row=0, column=1, sticky="nsew", padx=6)

        self.session_panel = _SummaryPanel(self.summary_frame, "Session Summary")
        self.session_panel.grid(row=0, column=2, sticky="nsew", padx=(6, 0))

        self.summary_frame.grid_columnconfigure(0, weight=1)
        self.summary_frame.grid_columnconfigure(1, weight=1)
        self.summary_frame.grid_columnconfigure(2, weight=1)

        self.refresh()

    def refresh(self) -> None:
        dashboard = self.data_provider.get_dashboard()
        self._refresh_setup_status()

        for child in self.cards_frame.winfo_children():
            child.destroy()

        for idx, card in enumerate(dashboard.stat_cards):
            widget = StatCard(
                self.cards_frame,
                title=card.title,
                value=card.value,
                subtitle=card.subtitle,
                tone=card.tone,
            )
            row = idx // 3
            col = idx % 3
            widget.grid(row=row, column=col, sticky="nsew", padx=6, pady=6)

        for col in range(3):
            self.cards_frame.grid_columnconfigure(col, weight=1)

        self.jobs_table.set_rows([_job_to_row(job) for job in dashboard.recent_jobs])
        self.accounts_table.set_rows([_account_to_row(acc) for acc in dashboard.recent_accounts])

        self.runtime_panel.set_items(
            [
                (
                    runtime.name,
                    f"{runtime.role} | ip {runtime.verified_ip} | browser {runtime.browser_state}",
                    runtime.state,
                )
                for runtime in dashboard.runtime_summary
            ]
        )
        self.proxy_panel.set_items(
            [
                (
                    proxy.source,
                    f"available {proxy.available}/{proxy.total} | consumed {proxy.consumed}",
                    proxy.status,
                )
                for proxy in dashboard.proxy_summary
            ]
        )
        self.session_panel.set_items(
            [
                (
                    session.phone_key,
                    f"mode {session.session_mode} | py={session.pyrogram} te={session.telethon}",
                    session.state,
                )
                for session in dashboard.session_summary
            ]
        )

    def _refresh_setup_status(self) -> None:
        report = self.setup_readiness.run()
        if report.ready:
            self.create_template_btn.configure(state="disabled")
            self.setup_status_badge.configure(
                text="ready",
                bg="#1f4a3b",
                fg="#9af3ce",
            )
            self.setup_status_text.configure(
                text="All setup checks passed. Job runs are allowed.",
                fg=APP_COLORS["success"],
            )
            return

        first = report.blockers[0] if report.blockers else "Setup is not ready."
        remaining = max(0, len(report.blockers) - 1)
        suffix = f" (+{remaining} more blockers)" if remaining else ""
        self.create_template_btn.configure(state="normal")
        self.setup_status_badge.configure(
            text="required",
            bg="#4e3d1c",
            fg="#ffd693",
        )
        self.setup_status_text.configure(
            text=f"{first}{suffix}",
            fg=APP_COLORS["warning"],
        )

    def _on_create_template(self) -> None:
        result = self.setup_actions.ensure_template()
        if result.ok:
            messagebox.showinfo("Template Setup", result.message)
        else:
            messagebox.showerror("Template Setup", result.message)
        self.refresh()

    def _copy_selected_job_id(self) -> None:
        row = self.jobs_table.get_selected_row()
        if not row:
            messagebox.showwarning("Dashboard", "Select a job from the recent jobs table first.")
            return
        raw = str(row.get("job_id") or "").replace(" *", "").strip()
        copy_to_clipboard(self, raw, label="Job ID")


class _SummaryPanel(tk.Frame):
    def __init__(self, parent: tk.Widget, title: str):
        super().__init__(
            parent,
            bg=APP_COLORS["panel"],
            highlightthickness=1,
            highlightbackground=APP_COLORS["border"],
            padx=10,
            pady=10,
        )
        self.title = tk.Label(
            self,
            text=title,
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["muted"],
            font=(FONT_FAMILY, 10, "bold"),
            anchor="w",
        )
        self.title.pack(fill="x", pady=(0, 8))
        self.body = tk.Frame(self, bg=APP_COLORS["panel"])
        self.body.pack(fill="both", expand=True)

    def set_items(self, items: list[tuple[str, str, str]]) -> None:
        for child in self.body.winfo_children():
            child.destroy()

        for title, subtitle, status in items:
            row = tk.Frame(self.body, bg=APP_COLORS["panel"])
            row.pack(fill="x", pady=4)

            labels = tk.Frame(row, bg=APP_COLORS["panel"])
            labels.pack(side="left", fill="x", expand=True)

            tk.Label(
                labels,
                text=title,
                bg=APP_COLORS["panel"],
                fg=APP_COLORS["text"],
                font=(FONT_FAMILY, 10, "bold"),
                anchor="w",
            ).pack(fill="x")
            tk.Label(
                labels,
                text=subtitle,
                bg=APP_COLORS["panel"],
                fg=APP_COLORS["muted"],
                font=(FONT_FAMILY, 9),
                anchor="w",
            ).pack(fill="x")

            StatusBadge(row, text=status, tone=tone_for_status(status)).pack(side="right")


def _job_to_row(job) -> dict[str, str]:
    return {
        "job_id": job.job_id,
        "name": job.name,
        "target": str(job.target),
        "session_mode": job.session_mode,
        "completed": str(job.completed),
        "partial": str(job.partial),
        "failed": str(job.failed),
        "status": job.status,
        "stop_reason": job.stop_reason,
    }


def _account_to_row(account) -> dict[str, str]:
    return {
        "phone_key": account.phone_key,
        "state": account.state,
        "runtime_name": account.runtime_name,
        "telegram_status": account.telegram_status,
        "mytelegram_status": account.mytelegram_status,
        "session_build_mode": account.session_build_mode,
        "updated_at": account.updated_at,
    }
