from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from app.licensing.service import ActivationService
from gui.theme import APP_COLORS, FONT_FAMILY
from gui.utils.assets import load_app_logo


class ActivationDialog(tk.Toplevel):
    def __init__(self, parent: tk.Tk, *, activation_service: ActivationService):
        super().__init__(parent)
        self.parent = parent
        self.activation_service = activation_service
        self.activated = False

        self.title("Activate Product Key")
        self.geometry("520x330")
        self.resizable(False, False)
        self.configure(bg=APP_COLORS["panel"])
        if self._can_use_parent_transient(parent):
            self.transient(parent)
        self.grab_set()

        self.key_var = tk.StringVar()
        self.status_var = tk.StringVar(value="Enter your product key to continue.")
        self.status_color = APP_COLORS["muted"]

        self._logo = load_app_logo(self, max_size=56)
        self._build_ui()

        self.bind("<Return>", self._on_activate)
        self.bind("<Escape>", self._on_close)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.update_idletasks()
        self._center_on_screen()
        self.entry.focus_set()

    def _can_use_parent_transient(self, parent: tk.Tk) -> bool:
        try:
            return str(parent.state()).lower() not in {"withdrawn", "iconic"}
        except Exception:
            return False

    def _build_ui(self) -> None:
        body = tk.Frame(self, bg=APP_COLORS["panel"], padx=16, pady=14)
        body.pack(fill="both", expand=True)

        if self._logo is not None:
            tk.Label(body, image=self._logo, bg=APP_COLORS["panel"]).pack(anchor="center", pady=(0, 8))

        tk.Label(
            body,
            text="Automation Control Panel",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["text"],
            font=(FONT_FAMILY, 16, "bold"),
        ).pack(anchor="center")
        tk.Label(
            body,
            text="Product Key Activation",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["muted"],
            font=(FONT_FAMILY, 10),
        ).pack(anchor="center", pady=(2, 10))

        note = (
            "This is local activation test mode (v1).\n"
            "Use a valid test key to unlock the app."
        )
        tk.Label(
            body,
            text=note,
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["muted"],
            font=(FONT_FAMILY, 9),
            justify="center",
        ).pack(anchor="center", pady=(0, 10))

        form = tk.Frame(body, bg=APP_COLORS["panel"])
        form.pack(fill="x")
        tk.Label(
            form,
            text="Product Key",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["text"],
            font=(FONT_FAMILY, 10, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 4))
        self.entry = ttk.Entry(form, textvariable=self.key_var)
        self.entry.pack(fill="x")

        self.status_label = tk.Label(
            body,
            textvariable=self.status_var,
            bg=APP_COLORS["panel"],
            fg=self.status_color,
            font=(FONT_FAMILY, 9),
            anchor="w",
            justify="left",
        )
        self.status_label.pack(fill="x", pady=(10, 0))

        buttons = tk.Frame(body, bg=APP_COLORS["panel"])
        buttons.pack(fill="x", pady=(14, 0))
        ttk.Button(buttons, text="Exit", style="Secondary.TButton", command=self._on_close).pack(side="right")
        ttk.Button(
            buttons,
            text="Activate",
            style="Primary.TButton",
            command=self._on_activate,
        ).pack(side="right", padx=(0, 8))

    def _on_activate(self, _event=None) -> None:
        key = self.key_var.get().strip()
        result = self.activation_service.activate(key)
        if result.ok:
            self._set_status(result.message, tone="success")
            self.activated = True
            self.destroy()
            return
        self._set_status(result.message, tone="danger")

    def _on_close(self, _event=None) -> None:
        self.activated = False
        self.destroy()

    def _set_status(self, text: str, *, tone: str) -> None:
        self.status_var.set(text)
        color = APP_COLORS["muted"]
        if tone == "success":
            color = APP_COLORS["success"]
        elif tone == "danger":
            color = APP_COLORS["danger"]
        self.status_label.configure(fg=color)

    def _center_on_screen(self) -> None:
        try:
            width = self.winfo_width()
            height = self.winfo_height()
            x = (self.winfo_screenwidth() - width) // 2
            y = (self.winfo_screenheight() - height) // 2
            self.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")
        except Exception:
            pass
