from __future__ import annotations

from datetime import datetime, timezone
import logging
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

from gui.services.account_rescue_service import AccountRescueService
from gui.services.common import parse_iso, read_json
from gui.state.view_models import GUIDataProvider, TableColumnVM
from gui.theme import APP_COLORS, FONT_FAMILY
from gui.utils.ui_actions import copy_to_clipboard, open_path_in_explorer
from gui.widgets.action_bar import ActionBar
from gui.widgets.table_panel import TablePanel


class AccountsView(tk.Frame):
    def __init__(self, parent: tk.Widget, data_provider: GUIDataProvider):
        super().__init__(parent, bg=APP_COLORS["bg"])
        self.data_provider = data_provider
        self.account_rescue = AccountRescueService()
        self.logger = logging.getLogger("automation").getChild("gui.accounts_view")
        self._rescue_panel_visible = True

        ActionBar(
            self,
            title="Accounts",
            note="Live account snapshots from data/accounts/{active|success|failed}.",
            actions=["Refresh", "Copy Phone", "Open Current Folder"],
            action_map={
                "Refresh": self.refresh,
                "Copy Phone": self._copy_selected_phone,
                "Open Current Folder": self._open_current_bucket_folder,
            },
            enabled=True,
        ).pack(fill="x", pady=(0, 10))

        self.rescue_panel = tk.Frame(
            self,
            bg=APP_COLORS["panel"],
            highlightthickness=1,
            highlightbackground=APP_COLORS["border"],
            padx=10,
            pady=8,
        )
        self.rescue_panel.pack(fill="x", pady=(0, 10))

        rescue_head = tk.Frame(self.rescue_panel, bg=APP_COLORS["panel"])
        rescue_head.pack(fill="x")
        tk.Label(
            rescue_head,
            text="Partial Accounts Needing Completion",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["text"],
            font=(FONT_FAMILY, 10, "bold"),
            anchor="w",
        ).pack(side="left")
        self.rescue_summary_text = tk.Label(
            rescue_head,
            text="",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["muted"],
            font=(FONT_FAMILY, 9),
            anchor="e",
        )
        self.rescue_summary_text.pack(side="right")

        rescue_columns = [
            TableColumnVM("phone_key", "Phone", 150),
            TableColumnVM("state", "State", 140, "center"),
            TableColumnVM("partial_reason", "Partial Reason", 320),
            TableColumnVM("runtime_name", "Runtime", 200),
            TableColumnVM("cooldown", "Ready", 280),
            TableColumnVM("updated_at", "Updated", 170),
        ]
        self.rescue_table = TablePanel(
            self.rescue_panel,
            "Rescue Queue",
            columns=rescue_columns,
            height=4,
        )
        self.rescue_table.pack(fill="x")

        rescue_actions = tk.Frame(self.rescue_panel, bg=APP_COLORS["panel"])
        rescue_actions.pack(fill="x", pady=(8, 0))
        ttk.Button(
            rescue_actions,
            text="Retry Remaining Steps",
            style="Primary.TButton",
            command=self._retry_selected_partial_account,
        ).pack(side="left")
        ttk.Button(
            rescue_actions,
            text="Retry (Visible Browser)",
            style="Secondary.TButton",
            command=self._retry_selected_partial_account_visible,
        ).pack(side="left", padx=(8, 0))

        self.rescue_status_text = tk.Label(
            self.rescue_panel,
            text="",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["muted"],
            font=(FONT_FAMILY, 9),
            anchor="w",
            justify="left",
            wraplength=980,
        )
        self.rescue_status_text.pack(fill="x", pady=(6, 0))

        columns = [
            TableColumnVM("phone_key", "Phone"),
            TableColumnVM("country", "Country", 100),
            TableColumnVM("operator", "Operator", 110),
            TableColumnVM("status", "Status", 100),
            TableColumnVM("state", "Lifecycle", 140),
            TableColumnVM("workflow_state", "Workflow State", 130, "center"),
            TableColumnVM("partial_reason", "Partial Reason", 240),
            TableColumnVM("session_build_mode", "Session Type", 105, "center"),
            TableColumnVM("api_configured", "API Configured", 110, "center"),
            TableColumnVM("runtime_name", "Runtime", 190),
            TableColumnVM("telegram_status", "Telegram", 100, "center"),
            TableColumnVM("mytelegram_status", "MyTelegram", 110, "center"),
            TableColumnVM("created_at", "Created", 160),
            TableColumnVM("updated_at", "Updated", 130),
        ]

        self.tables: dict[str, TablePanel] = {}
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True)

        for bucket in ("active", "success", "failed"):
            tab = tk.Frame(self.notebook, bg=APP_COLORS["bg"])
            table = TablePanel(tab, f"{bucket.title()} Accounts", columns=columns, height=14)
            table.pack(fill="both", expand=True, padx=2, pady=2)
            self.notebook.add(tab, text=bucket.title())
            self.tables[bucket] = table

        self.footer = tk.Label(
            self,
            text="Workflow states: NEW, STAGE1_READY, STAGE2_PENDING, STAGE3_PENDING, COMPLETE, FAILED_HARD.",
            bg=APP_COLORS["bg"],
            fg=APP_COLORS["muted"],
            font=(FONT_FAMILY, 9),
            anchor="w",
        )
        self.footer.pack(fill="x", pady=(10, 0))

        self.refresh()

    def _set_rescue_panel_visible(self, visible: bool) -> None:
        if visible:
            if not self._rescue_panel_visible:
                self.rescue_panel.pack(fill="x", pady=(0, 10), before=self.notebook)
            self._rescue_panel_visible = True
            return
        if self._rescue_panel_visible:
            self.rescue_panel.pack_forget()
        self._rescue_panel_visible = False

    def refresh(self) -> None:
        self._refresh_rescue_panel()
        grouped = self.data_provider.get_accounts_by_bucket()
        for bucket, table in self.tables.items():
            rows = []
            for account in grouped.get(bucket, []):
                rows.append(
                    {
                        "phone_key": account.phone_key,
                        "country": account.country,
                        "operator": account.operator,
                        "status": account.status,
                        "state": account.state,
                        "workflow_state": account.workflow_state,
                        "partial_reason": account.partial_reason,
                        "session_build_mode": account.session_build_mode,
                        "api_configured": account.api_configured,
                        "runtime_name": account.runtime_name,
                        "telegram_status": account.telegram_status,
                        "mytelegram_status": account.mytelegram_status,
                        "created_at": account.created_at,
                        "updated_at": account.updated_at,
                        "source_path": account.source_path,
                    }
                )
            table.set_rows(rows)

    def _refresh_rescue_panel(self) -> None:
        items = self.account_rescue.list_partial_accounts(job_id=None)
        rows: list[dict[str, str]] = []
        for item in items:
            ready_label = self._compute_ready_label(item)
            rows.append(
                {
                    "phone_key": item.phone_key,
                    "state": item.state,
                    "partial_reason": item.partial_reason,
                    "runtime_name": item.runtime_name or "-",
                    "cooldown": ready_label,
                    "updated_at": item.updated_at,
                    "source_path": item.source_path,
                }
            )
        self.rescue_table.set_rows(rows)
        self._set_rescue_panel_visible(bool(rows))

        if rows:
            self.rescue_summary_text.configure(text=f"Rescuable accounts: {len(rows)}")
            self.rescue_status_text.configure(
                text="Select a partial account and run headless retry or visible-browser retry.",
                fg=APP_COLORS["muted"],
            )
        else:
            self.rescue_summary_text.configure(text="")
            self.rescue_status_text.configure(
                text="No rescuable partial accounts found.",
                fg=APP_COLORS["muted"],
            )

    def _compute_ready_label(self, item) -> str:
        next_allowed_raw = ""
        cooldown_required = False
        try:
            payload = read_json(Path(str(item.source_path or "")))
            if isinstance(payload, dict):
                mt = payload.get("my_telegram") if isinstance(payload.get("my_telegram"), dict) else {}
                anti_abuse = payload.get("anti_abuse") if isinstance(payload.get("anti_abuse"), dict) else {}
                next_allowed_raw = str((mt or {}).get("next_allowed_mytg_attempt_at") or "").strip()
                cooldown_required = bool((anti_abuse or {}).get("cooldown_required"))
        except Exception:
            next_allowed_raw = ""
            cooldown_required = False

        now_utc = datetime.now(timezone.utc)
        next_allowed_dt = parse_iso(next_allowed_raw) if next_allowed_raw else None

        if next_allowed_dt and next_allowed_dt > now_utc:
            local_until = next_allowed_dt.astimezone().strftime("%Y-%m-%d %H:%M")
            self.logger.debug(
                "gui_account_ready_state phone_key=%s ready=%s reason=%s",
                item.phone_key,
                False,
                "next_allowed_mytg_attempt_future",
            )
            return f"Ready at {local_until} (local)"

        if cooldown_required:
            if next_allowed_raw:
                if next_allowed_dt:
                    local_until = next_allowed_dt.astimezone().strftime("%Y-%m-%d %H:%M")
                    self.logger.debug(
                        "gui_account_ready_state phone_key=%s ready=%s reason=%s",
                        item.phone_key,
                        False,
                        "anti_abuse_cooldown_required",
                    )
                    return f"Ready at {local_until} (local)"
                self.logger.debug(
                    "gui_account_ready_state phone_key=%s ready=%s reason=%s",
                    item.phone_key,
                    False,
                    "anti_abuse_cooldown_required_raw_timestamp",
                )
                return f"Ready at {next_allowed_raw}"
            self.logger.debug(
                "gui_account_ready_state phone_key=%s ready=%s reason=%s",
                item.phone_key,
                False,
                "anti_abuse_cooldown_required",
            )
            return "Cooldown active"

        if item.cooldown_until and not item.cooldown_ready:
            local_until = self._format_local_cooldown(item.cooldown_until)
            remaining = self._format_remaining(item.cooldown_until)
            suffix = f" ({remaining})" if remaining else ""
            self.logger.debug(
                "gui_account_ready_state phone_key=%s ready=%s reason=%s",
                item.phone_key,
                False,
                "legacy_cooldown_until_future",
            )
            return f"Cooldown until {local_until} (local){suffix}"
        if item.cooldown_until and item.cooldown_ready:
            local_until = self._format_local_cooldown(item.cooldown_until)
            self.logger.debug(
                "gui_account_ready_state phone_key=%s ready=%s reason=%s",
                item.phone_key,
                True,
                "legacy_cooldown_finished",
            )
            return f"Ready (cooldown ended: {local_until} local)"

        self.logger.debug(
            "gui_account_ready_state phone_key=%s ready=%s reason=%s",
            item.phone_key,
            True,
            "ready_now",
        )
        return "Ready now"

    def _retry_selected_partial_account(self) -> None:
        self._retry_selected_partial_account_mode(mode="headless")

    def _retry_selected_partial_account_visible(self) -> None:
        self._retry_selected_partial_account_mode(mode="visible")

    def _retry_selected_partial_account_mode(self, *, mode: str) -> None:
        row = self.rescue_table.get_selected_row()
        title = "Retry Remaining Steps" if mode != "visible" else "Retry (Visible Browser)"
        if not row:
            messagebox.showwarning(title, "Select a partial account first.")
            return
        phone_key = str(row.get("phone_key") or "").strip()
        state = str(row.get("state") or "").strip()
        if not phone_key:
            messagebox.showerror(title, "Unable to resolve selected account.")
            return
        if mode == "visible":
            prompt = (
                f"Retry remaining steps for account {phone_key} (state={state or '-'}) "
                "using visible strict-proxied browser mode?"
            )
        else:
            prompt = f"Retry remaining steps for account {phone_key} (state={state or '-'})?"
        should_retry = messagebox.askyesno(title, prompt)
        if not should_retry:
            return
        result = self.account_rescue.retry_remaining_steps(phone_key=phone_key, force=False, mode=mode)
        if not result.ok:
            messagebox.showerror(title, result.message)
            self.refresh()
            return
        if result.still_partial:
            messagebox.showwarning(title, result.message)
        else:
            messagebox.showinfo(title, result.message)
        self.refresh()

    def _format_local_cooldown(self, value: str) -> str:
        dt = parse_iso(value)
        if not dt:
            return str(value or "-")
        return dt.astimezone().strftime("%Y-%m-%d %H:%M")

    def _format_remaining(self, value: str) -> str:
        dt = parse_iso(value)
        if not dt:
            return ""
        seconds = int((dt - datetime.now(timezone.utc)).total_seconds())
        if seconds <= 0:
            return "about 0m remaining"
        minutes = (seconds + 59) // 60
        hours = minutes // 60
        rem_minutes = minutes % 60
        if hours and rem_minutes:
            return f"about {hours}h {rem_minutes}m remaining"
        if hours:
            return f"about {hours}h remaining"
        return f"about {rem_minutes}m remaining"

    def _active_bucket(self) -> str:
        idx = self.notebook.index(self.notebook.select())
        return ("active", "success", "failed")[idx]

    def _selected_row(self) -> dict[str, str] | None:
        bucket = self._active_bucket()
        table = self.tables.get(bucket)
        if not table:
            return None
        return table.get_selected_row()

    def _copy_selected_phone(self) -> None:
        row = self._selected_row()
        if not row:
            messagebox.showwarning("Accounts", "Select an account first.")
            return
        copy_to_clipboard(self, str(row.get("phone_key") or ""), label="Phone")

    def _open_current_bucket_folder(self) -> None:
        bucket = self._active_bucket()
        folder = f"data/accounts/{bucket}"
        ok, err = open_path_in_explorer(folder)
        if not ok:
            messagebox.showerror("Accounts", err)
