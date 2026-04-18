from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from gui.theme import APP_COLORS, FONT_FAMILY


DEFAULT_PRIMARY_ACTIONS = {
    "Run Job",
    "Create Job",
    "Save",
}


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
        primary_actions: set[str] | None = None,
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
        primary_actions = set(primary_actions or set())
        for action in actions:
            if action in DEFAULT_PRIMARY_ACTIONS:
                primary_actions.add(action)
        for action in actions:
            handler = handlers.get(action)
            style_name = "Primary.TButton" if action in primary_actions else "Secondary.TButton"
            button = ttk.Button(
                right,
                text=action,
                style=style_name,
                command=handler if handler else (lambda: None),
            )
            is_enabled = enabled and (action in enabled_actions) and (handler is not None)
            if not is_enabled:
                button.state(["disabled"])
            button.pack(side="left", padx=(0, 6))
