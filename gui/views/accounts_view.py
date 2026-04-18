from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from gui.state.view_models import GUIDataProvider, TableColumnVM
from gui.theme import APP_COLORS, FONT_FAMILY
from gui.utils.ui_actions import copy_to_clipboard, open_path_in_explorer
from gui.widgets.action_bar import ActionBar
from gui.widgets.table_panel import TablePanel


class AccountsView(tk.Frame):
    def __init__(self, parent: tk.Widget, data_provider: GUIDataProvider):
        super().__init__(parent, bg=APP_COLORS["bg"])
        self.data_provider = data_provider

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

        columns = [
            TableColumnVM("phone_key", "Phone"),
            TableColumnVM("country", "Country", 100),
            TableColumnVM("operator", "Operator", 110),
            TableColumnVM("status", "Status", 100),
            TableColumnVM("state", "State", 150),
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
            text="State terms match workflow runner: COMPLETE, MYTG_API_FORM_PENDING, SESSION_PENDING, FAILED.",
            bg=APP_COLORS["bg"],
            fg=APP_COLORS["muted"],
            font=(FONT_FAMILY, 9),
            anchor="w",
        )
        self.footer.pack(fill="x", pady=(10, 0))

        self.refresh()

    def refresh(self) -> None:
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
