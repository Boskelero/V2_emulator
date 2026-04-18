from __future__ import annotations

import tkinter as tk
from tkinter import messagebox

from gui.state.view_models import GUIDataProvider, TableColumnVM
from gui.theme import APP_COLORS, FONT_FAMILY
from gui.utils.ui_actions import open_path_in_explorer
from gui.widgets.action_bar import ActionBar
from gui.widgets.table_panel import TablePanel


class SettingsView(tk.Frame):
    def __init__(self, parent: tk.Widget, data_provider: GUIDataProvider):
        super().__init__(parent, bg=APP_COLORS["bg"])
        self.data_provider = data_provider

        ActionBar(
            self,
            title="Settings and Integration Map",
            note="Read-only configuration map from local files/env.",
            actions=["Refresh", "Open Accounts Folder", "Open Runtime Folder", "Open Logs Folder"],
            action_map={
                "Refresh": self.refresh,
                "Open Accounts Folder": self._open_accounts,
                "Open Runtime Folder": self._open_runtime,
                "Open Logs Folder": self._open_logs,
            },
            enabled=True,
        ).pack(fill="x", pady=(0, 10))

        columns = [
            TableColumnVM("key", "Key", 220),
            TableColumnVM("value", "Value", 360),
            TableColumnVM("note", "Note", 500),
        ]
        self.table = TablePanel(self, "Current System Mapping", columns=columns, height=17)
        self.table.pack(fill="both", expand=True)

        self.footer = tk.Label(
            self,
            text="Settings page is read-only in this phase.",
            bg=APP_COLORS["bg"],
            fg=APP_COLORS["muted"],
            font=(FONT_FAMILY, 9),
            anchor="w",
        )
        self.footer.pack(fill="x", pady=(10, 0))

        self.refresh()

    def refresh(self) -> None:
        rows = []
        for item in self.data_provider.get_settings():
            rows.append({"key": item.key, "value": item.value, "note": item.note})
        self.table.set_rows(rows)

    def _open_accounts(self) -> None:
        ok, err = open_path_in_explorer("data/accounts")
        if not ok:
            messagebox.showerror("Settings", err)

    def _open_runtime(self) -> None:
        ok, err = open_path_in_explorer("data/runtime")
        if not ok:
            messagebox.showerror("Settings", err)

    def _open_logs(self) -> None:
        ok, err = open_path_in_explorer("logs")
        if not ok:
            messagebox.showerror("Settings", err)
