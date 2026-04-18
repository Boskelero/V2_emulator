from __future__ import annotations

import tkinter as tk

from gui.theme import APP_COLORS, FONT_FAMILY
from gui.widgets.status_badge import StatusBadge


class StatCard(tk.Frame):
    def __init__(self, parent: tk.Widget, *, title: str, value: str, subtitle: str, tone: str = "neutral"):
        super().__init__(
            parent,
            bg=APP_COLORS["panel_alt"],
            highlightthickness=1,
            highlightbackground=APP_COLORS["border"],
            padx=12,
            pady=10,
        )

        top = tk.Frame(self, bg=APP_COLORS["panel_alt"])
        top.pack(fill="x")
        tk.Label(
            top,
            text=title,
            bg=APP_COLORS["panel_alt"],
            fg=APP_COLORS["muted"],
            font=(FONT_FAMILY, 9, "bold"),
            anchor="w",
        ).pack(side="left", fill="x", expand=True)
        StatusBadge(top, text=tone, tone=tone).pack(side="right")

        tk.Label(
            self,
            text=value,
            bg=APP_COLORS["panel_alt"],
            fg=APP_COLORS["text"],
            font=(FONT_FAMILY, 22, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(8, 2))

        tk.Label(
            self,
            text=subtitle or "-",
            bg=APP_COLORS["panel_alt"],
            fg=APP_COLORS["muted"],
            font=(FONT_FAMILY, 9),
            anchor="w",
        ).pack(fill="x")

