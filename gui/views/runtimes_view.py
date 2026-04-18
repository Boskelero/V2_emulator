from __future__ import annotations

import tkinter as tk
from tkinter import messagebox

from gui.state.view_models import GUIDataProvider, TableColumnVM
from gui.theme import APP_COLORS, FONT_FAMILY
from gui.utils.ui_actions import copy_to_clipboard, open_path_in_explorer
from gui.widgets.action_bar import ActionBar
from gui.widgets.table_panel import TablePanel


class RuntimesView(tk.Frame):
    def __init__(self, parent: tk.Widget, data_provider: GUIDataProvider):
        super().__init__(parent, bg=APP_COLORS["bg"])
        self.data_provider = data_provider

        ActionBar(
            self,
            title="Runtimes",
            note="Runtime state inferred from account snapshots and browser state files.",
            actions=["Refresh", "Copy Runtime", "Open Runtime Source Folder", "Clone Runtime (Next Phase)"],
            action_map={
                "Refresh": self.refresh,
                "Copy Runtime": self._copy_runtime_name,
                "Open Runtime Source Folder": self._open_runtime_source_folder,
            },
            enabled_actions={"Refresh", "Copy Runtime", "Open Runtime Source Folder"},
            enabled=True,
        ).pack(fill="x", pady=(0, 10))

        columns = [
            TableColumnVM("name", "Runtime", 220),
            TableColumnVM("role", "Role", 130),
            TableColumnVM("state", "Status", 170),
            TableColumnVM("verified_ip", "Verified IP", 140),
            TableColumnVM("host_ip", "Host IP", 140),
            TableColumnVM("browser_state", "Browser State", 110, "center"),
            TableColumnVM("session_presence", "Session Exports", 130, "center"),
            TableColumnVM("last_seen", "Last Seen", 150),
            TableColumnVM("source_path", "Source Path", 360),
        ]
        self.table = TablePanel(self, "LDPlayer Runtime Inventory", columns=columns, height=16)
        self.table.pack(fill="both", expand=True)

        self.footer = tk.Label(
            self,
            text="Role terms mirror existing flow: template, active_runtime, preserved_runtime.",
            bg=APP_COLORS["bg"],
            fg=APP_COLORS["muted"],
            font=(FONT_FAMILY, 9),
            anchor="w",
        )
        self.footer.pack(fill="x", pady=(10, 0))

        self.refresh()

    def refresh(self) -> None:
        rows = []
        for runtime in self.data_provider.get_runtimes():
            rows.append(
                {
                    "name": runtime.name,
                    "role": runtime.role,
                    "state": runtime.state,
                    "verified_ip": runtime.verified_ip,
                    "host_ip": runtime.host_ip,
                    "browser_state": runtime.browser_state,
                    "session_presence": runtime.session_presence,
                    "last_seen": runtime.last_seen,
                    "source_path": runtime.source_path,
                }
            )
        self.table.set_rows(rows)

    def _copy_runtime_name(self) -> None:
        row = self.table.get_selected_row()
        if not row:
            messagebox.showwarning("Runtimes", "Select a runtime row first.")
            return
        copy_to_clipboard(self, str(row.get("name") or ""), label="Runtime name")

    def _open_runtime_source_folder(self) -> None:
        row = self.table.get_selected_row()
        if not row:
            messagebox.showwarning("Runtimes", "Select a runtime row first.")
            return
        from pathlib import Path

        source = str(row.get("source_path") or "").strip()
        if not source or source == "-":
            source = "data/runtime"
        path = Path(source)
        folder = path.parent if path.suffix else path
        ok, err = open_path_in_explorer(folder)
        if not ok:
            messagebox.showerror("Runtimes", err)
