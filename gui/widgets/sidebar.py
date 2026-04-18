from __future__ import annotations

import tkinter as tk
from typing import Callable

from gui.state.view_models import NavItem
from gui.theme import APP_COLORS, FONT_FAMILY


class Sidebar(tk.Frame):
    def __init__(
        self,
        parent: tk.Widget,
        *,
        nav_items: list[NavItem],
        on_select: Callable[[str], None],
        width: int = 220,
    ):
        super().__init__(parent, bg=APP_COLORS["panel"], width=width, padx=12, pady=14)
        self.pack_propagate(False)
        self.grid_propagate(False)
        self.on_select = on_select
        self._buttons: dict[str, tk.Button] = {}

        brand = tk.Label(
            self,
            text="AUTOMATION\nCONTROL",
            justify="left",
            anchor="w",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["text"],
            font=(FONT_FAMILY, 14, "bold"),
        )
        brand.pack(fill="x", pady=(2, 16))

        subtitle = tk.Label(
            self,
            text="CLI-compatible GUI template",
            justify="left",
            anchor="w",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["muted"],
            font=(FONT_FAMILY, 9),
        )
        subtitle.pack(fill="x", pady=(0, 12))

        for item in nav_items:
            button = tk.Button(
                self,
                text=item.label,
                command=lambda route=item.route: self.on_select(route),
                bg=APP_COLORS["panel"],
                fg=APP_COLORS["text"],
                activebackground="#273646",
                activeforeground=APP_COLORS["text"],
                relief="flat",
                bd=0,
                padx=12,
                pady=8,
                anchor="w",
                font=(FONT_FAMILY, 10),
            )
            button.pack(fill="x", pady=3)
            self._buttons[item.route] = button

        self.footer = tk.Label(
            self,
            text="GUI control panel",
            anchor="w",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["muted"],
            font=(FONT_FAMILY, 9),
        )
        self.footer.pack(side="bottom", fill="x", pady=(10, 0))

    def set_active(self, route: str) -> None:
        for key, button in self._buttons.items():
            if key == route:
                button.configure(bg=APP_COLORS["accent"], fg="#0d141f")
            else:
                button.configure(bg=APP_COLORS["panel"], fg=APP_COLORS["text"])
