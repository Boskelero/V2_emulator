from __future__ import annotations

import tkinter as tk
from tkinter import messagebox

from gui.state.view_models import GUIDataProvider, TableColumnVM
from gui.theme import APP_COLORS, FONT_FAMILY
from gui.utils.ui_actions import copy_to_clipboard, open_path_in_explorer
from gui.widgets.action_bar import ActionBar
from gui.widgets.table_panel import TablePanel


class LogsView(tk.Frame):
    def __init__(self, parent: tk.Widget, data_provider: GUIDataProvider):
        super().__init__(parent, bg=APP_COLORS["bg"])
        self.data_provider = data_provider

        ActionBar(
            self,
            title="Logs and Diagnostics",
            note="Recent lines from logs/app.log (newest first). Read-only.",
            actions=["Refresh", "Copy Line", "Open Logs Folder", "Run Diagnostics (Next Phase)"],
            action_map={
                "Refresh": self.refresh,
                "Copy Line": self._copy_selected_line,
                "Open Logs Folder": self._open_logs_folder,
            },
            enabled_actions={"Refresh", "Copy Line", "Open Logs Folder"},
            enabled=True,
        ).pack(fill="x", pady=(0, 10))

        columns = [
            TableColumnVM("timestamp", "Timestamp", 160),
            TableColumnVM("level", "Level", 90, "center"),
            TableColumnVM("source", "Source", 250),
            TableColumnVM("message", "Message", 620),
        ]
        self.table = TablePanel(self, "Recent Logs", columns=columns, height=14)
        self.table.pack(fill="both", expand=True)

        self.hint = tk.Label(
            self,
            text="Diagnostics to surface later: backend list, ADB availability, LDPlayer instance visibility.",
            bg=APP_COLORS["bg"],
            fg=APP_COLORS["muted"],
            font=(FONT_FAMILY, 9),
            anchor="w",
        )
        self.hint.pack(fill="x", pady=(10, 0))

        self.refresh()

    def refresh(self) -> None:
        rows = []
        for entry in self.data_provider.get_logs():
            rows.append(
                {
                    "timestamp": entry.timestamp,
                    "level": entry.level,
                    "source": entry.source,
                    "message": entry.message,
                }
            )
        self.table.set_rows(rows)

    def _copy_selected_line(self) -> None:
        row = self.table.get_selected_row()
        if not row:
            messagebox.showwarning("Logs", "Select a log row first.")
            return
        text = f"{row.get('timestamp','-')} [{row.get('level','-')}] {row.get('source','-')}: {row.get('message','')}"
        copy_to_clipboard(self, text, label="Log line")

    def _open_logs_folder(self) -> None:
        ok, err = open_path_in_explorer("logs")
        if not ok:
            messagebox.showerror("Logs", err)
