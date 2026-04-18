from __future__ import annotations

import tkinter as tk

from gui.theme import APP_COLORS, FONT_FAMILY
from gui.widgets.status_badge import StatusBadge


class HeaderBar(tk.Frame):
    def __init__(self, parent: tk.Widget, *, title: str, subtitle: str, environment: str):
        super().__init__(
            parent,
            bg=APP_COLORS["panel"],
            highlightthickness=1,
            highlightbackground=APP_COLORS["border"],
            padx=14,
            pady=12,
        )
        self.base_title = title
        self.subtitle = subtitle

        left = tk.Frame(self, bg=APP_COLORS["panel"])
        left.pack(side="left", fill="x", expand=True)

        self.title_label = tk.Label(
            left,
            text=title,
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["text"],
            font=(FONT_FAMILY, 16, "bold"),
            anchor="w",
        )
        self.title_label.pack(fill="x")

        self.subtitle_label = tk.Label(
            left,
            text=subtitle,
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["muted"],
            font=(FONT_FAMILY, 10),
            anchor="w",
        )
        self.subtitle_label.pack(fill="x", pady=(2, 0))

        right = tk.Frame(self, bg=APP_COLORS["panel"])
        right.pack(side="right")
        StatusBadge(right, text=environment, tone="info").pack(anchor="e")

    def set_section(self, section: str) -> None:
        self.title_label.configure(text=f"{self.base_title} | {section}")

