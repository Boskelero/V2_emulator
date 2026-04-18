from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from gui.theme import APP_COLORS, FONT_FAMILY


class ActionBar(tk.Frame):
    def __init__(
        self,
        parent: tk.Widget,
        *,
        title: str,
        note: str,
        actions: list[str],
        action_map: dict[str, Callable[[], None]] | None = None,
        enabled_actions: set[str] | None = None,
        enabled: bool = False,
    ):
        super().__init__(
            parent,
            bg=APP_COLORS["panel"],
            highlightthickness=1,
            highlightbackground=APP_COLORS["border"],
            padx=12,
            pady=10,
        )

        left = tk.Frame(self, bg=APP_COLORS["panel"])
        left.pack(side="left", fill="x", expand=True)
        tk.Label(
            left,
            text=title,
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["text"],
            font=(FONT_FAMILY, 11, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            left,
            text=note,
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["muted"],
            font=(FONT_FAMILY, 9),
            anchor="w",
        ).pack(fill="x")

        right = tk.Frame(self, bg=APP_COLORS["panel"])
        right.pack(side="right")
        handlers = action_map or {}
        enabled_actions = enabled_actions or set(actions)
        for action in actions:
            handler = handlers.get(action)
            button = ttk.Button(
                right,
                text=action,
                style="Primary.TButton",
                command=handler if handler else (lambda: None),
            )
            is_enabled = enabled and (action in enabled_actions) and (handler is not None)
            if not is_enabled:
                button.state(["disabled"])
            button.pack(side="left", padx=4)
