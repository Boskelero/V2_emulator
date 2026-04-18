from __future__ import annotations

import tkinter as tk
from tkinter import ttk


FONT_FAMILY = "Segoe UI"

APP_COLORS = {
    "bg": "#0f141b",
    "panel": "#161d26",
    "panel_alt": "#1b2430",
    "border": "#2a3545",
    "text": "#e5edf7",
    "muted": "#9cacbe",
    "accent": "#34a4ff",
    "success": "#2fbf86",
    "warning": "#f2b84b",
    "danger": "#ef6a73",
    "info": "#5ca7ff",
    "neutral": "#7b8798",
}

BADGE_TONES = {
    "success": {"bg": "#1f4a3b", "fg": "#9af3ce"},
    "warning": {"bg": "#4e3d1c", "fg": "#ffd693"},
    "danger": {"bg": "#4f1f28", "fg": "#ffb4bb"},
    "info": {"bg": "#1f3550", "fg": "#abd2ff"},
    "neutral": {"bg": "#2b333f", "fg": "#c8d1dd"},
}


def apply_theme(root: tk.Tk) -> None:
    root.configure(bg=APP_COLORS["bg"])

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure("TFrame", background=APP_COLORS["bg"])
    style.configure("Panel.TFrame", background=APP_COLORS["panel"])
    style.configure(
        "TLabel",
        background=APP_COLORS["bg"],
        foreground=APP_COLORS["text"],
        font=(FONT_FAMILY, 10),
    )
    style.configure(
        "Panel.TLabel",
        background=APP_COLORS["panel"],
        foreground=APP_COLORS["text"],
        font=(FONT_FAMILY, 10),
    )
    style.configure(
        "HeaderTitle.TLabel",
        background=APP_COLORS["panel"],
        foreground=APP_COLORS["text"],
        font=(FONT_FAMILY, 16, "bold"),
    )
    style.configure(
        "HeaderSub.TLabel",
        background=APP_COLORS["panel"],
        foreground=APP_COLORS["muted"],
        font=(FONT_FAMILY, 10),
    )

    style.configure(
        "TButton",
        font=(FONT_FAMILY, 10, "bold"),
        padding=(12, 7),
        borderwidth=1,
        relief="flat",
        background=APP_COLORS["panel_alt"],
        foreground=APP_COLORS["text"],
    )
    style.map(
        "TButton",
        background=[
            ("pressed", "#1a2737"),
            ("active", "#223247"),
            ("disabled", "#1a212d"),
        ],
        foreground=[("disabled", "#6d7f93")],
        bordercolor=[
            ("pressed", APP_COLORS["accent"]),
            ("active", APP_COLORS["accent"]),
            ("disabled", "#2a3340"),
            ("!disabled", APP_COLORS["border"]),
        ],
    )
    style.configure(
        "Secondary.TButton",
        font=(FONT_FAMILY, 10, "bold"),
        padding=(12, 7),
        borderwidth=1,
        relief="flat",
        background=APP_COLORS["panel_alt"],
        foreground=APP_COLORS["text"],
    )
    style.map(
        "Secondary.TButton",
        background=[
            ("pressed", "#1a2737"),
            ("active", "#223247"),
            ("disabled", "#1a212d"),
        ],
        foreground=[("disabled", "#6d7f93")],
        bordercolor=[
            ("pressed", APP_COLORS["accent"]),
            ("active", APP_COLORS["accent"]),
            ("disabled", "#2a3340"),
            ("!disabled", APP_COLORS["border"]),
        ],
    )
    style.configure(
        "Primary.TButton",
        background=APP_COLORS["accent"],
        foreground="#0b1622",
        font=(FONT_FAMILY, 10, "bold"),
        padding=(12, 7),
        borderwidth=1,
        relief="flat",
    )
    style.map(
        "Primary.TButton",
        background=[
            ("pressed", "#2c95e5"),
            ("active", "#58b7ff"),
            ("disabled", "#2a4158"),
        ],
        foreground=[("disabled", "#6f8498")],
        bordercolor=[
            ("pressed", "#7bc5ff"),
            ("active", "#7bc5ff"),
            ("disabled", "#2a4158"),
            ("!disabled", APP_COLORS["accent"]),
        ],
    )

    style.configure(
        "Treeview",
        fieldbackground=APP_COLORS["panel_alt"],
        background=APP_COLORS["panel_alt"],
        foreground=APP_COLORS["text"],
        bordercolor=APP_COLORS["border"],
        rowheight=26,
        font=(FONT_FAMILY, 9),
    )
    style.configure(
        "Treeview.Heading",
        background=APP_COLORS["panel"],
        foreground=APP_COLORS["muted"],
        bordercolor=APP_COLORS["border"],
        relief="flat",
        font=(FONT_FAMILY, 9, "bold"),
    )
    style.map("Treeview", background=[("selected", "#2e4c69")], foreground=[("selected", APP_COLORS["text"])])
