from __future__ import annotations

import tkinter as tk
from tkinter import messagebox

from gui.state.view_models import GUIDataProvider, TableColumnVM
from gui.theme import APP_COLORS
from gui.utils.ui_actions import open_path_in_explorer
from gui.widgets.action_bar import ActionBar
from gui.widgets.stat_card import StatCard
from gui.widgets.table_panel import TablePanel


class SessionsView(tk.Frame):
    def __init__(self, parent: tk.Widget, data_provider: GUIDataProvider):
        super().__init__(parent, bg=APP_COLORS["bg"])
        self.data_provider = data_provider

        ActionBar(
            self,
            title="Sessions",
            note="Read-only session export inventory from sessions/<phone_key>/.",
            actions=["Refresh", "Open Session Folder", "Open Sessions Folder", "Run Validation (Next Phase)"],
            action_map={
                "Refresh": self.refresh,
                "Open Session Folder": self._open_folder,
                "Open Sessions Folder": self._open_sessions_root,
            },
            enabled_actions={"Refresh", "Open Session Folder", "Open Sessions Folder"},
            enabled=True,
        ).pack(fill="x", pady=(0, 10))

        self.cards_frame = tk.Frame(self, bg=APP_COLORS["bg"])
        self.cards_frame.pack(fill="x")

        columns = [
            TableColumnVM("phone_key", "Phone"),
            TableColumnVM("session_mode", "Mode", 90, "center"),
            TableColumnVM("pyrogram", "Pyrogram", 90, "center"),
            TableColumnVM("telethon", "Telethon", 90, "center"),
            TableColumnVM("state", "Account State", 150),
            TableColumnVM("created_at", "Created", 170),
            TableColumnVM("export_path", "Export Path", 380),
        ]
        self.table = TablePanel(self, "Session Build/Validation Status", columns=columns, height=15)
        self.table.pack(fill="both", expand=True, pady=(10, 0))

        self.refresh()

    def refresh(self) -> None:
        sessions = self.data_provider.get_sessions()

        for child in self.cards_frame.winfo_children():
            child.destroy()

        py_ready = sum(1 for row in sessions if row.pyrogram == "ready")
        te_ready = sum(1 for row in sessions if row.telethon == "ready")
        pending = sum(1 for row in sessions if "PENDING" in row.state.upper())

        cards = [
            ("Session Build Mode", "both", "Current active profile mode", "info"),
            ("Pyrogram Ready", str(py_ready), "Exported string ready", "success"),
            ("Telethon Ready", str(te_ready), "Exported string ready", "success"),
            ("Pending", str(pending), "Session or MyTelegram pending", "warning"),
        ]
        for idx, (title, value, subtitle, tone) in enumerate(cards):
            card = StatCard(self.cards_frame, title=title, value=value, subtitle=subtitle, tone=tone)
            card.grid(row=0, column=idx, sticky="nsew", padx=6, pady=6)
            self.cards_frame.grid_columnconfigure(idx, weight=1)

        rows = []
        for session in sessions:
            rows.append(
                {
                    "phone_key": session.phone_key,
                    "session_mode": session.session_mode,
                    "pyrogram": session.pyrogram,
                    "telethon": session.telethon,
                    "state": session.state,
                    "created_at": session.created_at,
                    "export_path": session.export_path,
                }
            )
        self.table.set_rows(rows)

    def _selected_row(self) -> dict[str, str] | None:
        return self.table.get_selected_row()

    def _open_folder(self) -> None:
        row = self._selected_row()
        if not row:
            messagebox.showwarning("Sessions", "Select a session row first.")
            return
        ok, err = open_path_in_explorer(str(row.get("export_path") or "sessions"))
        if not ok:
            messagebox.showerror("Sessions", err)

    def _open_sessions_root(self) -> None:
        ok, err = open_path_in_explorer("sessions")
        if not ok:
            messagebox.showerror("Sessions", err)
