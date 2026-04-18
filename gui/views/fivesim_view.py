from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from gui.services.fivesim_service import FiveSimDataService
from gui.state.view_models import GUIDataProvider
from gui.theme import APP_COLORS, BADGE_TONES, FONT_FAMILY
from gui.widgets.stat_card import StatCard


class FiveSimView(tk.Frame):
    def __init__(self, parent: tk.Widget, data_provider: GUIDataProvider):
        super().__init__(parent, bg=APP_COLORS["bg"])
        self.data_provider = data_provider
        self.service = FiveSimDataService()

        self.api_key_var = tk.StringVar()
        self.country_var = tk.StringVar()
        self.max_price_var = tk.StringVar()
        self.prefer_cheapest_var = tk.BooleanVar(value=True)
        self.show_api_key_var = tk.BooleanVar(value=False)

        self._status_text = tk.StringVar(value="Not configured")
        self._balance_text = tk.StringVar(value="-")
        self._last_checked_text = tk.StringVar(value="-")
        self._status_note_text = tk.StringVar(value="Global 5sim defaults used by the automation workflow.")

        self._build_layout()
        self.refresh()

    def refresh(self) -> None:
        state = self.service.load_form_state()
        self.api_key_var.set(state.api_key)
        self.country_var.set(state.country)
        self.max_price_var.set(_fmt_number(state.max_price_per_number))
        self.prefer_cheapest_var.set(bool(state.prefer_cheapest))

        self._balance_text.set("-")
        self._last_checked_text.set("-")
        self._status_note_text.set("Loaded from disk.")

        status, tone = self.service.status_for(self._collect_form_values())
        self._set_status(status, tone=tone)
        self._render_summary_cards()

    def _build_layout(self) -> None:
        self.cards_frame = tk.Frame(self, bg=APP_COLORS["bg"])
        self.cards_frame.pack(fill="x", pady=(0, 10))

        content = tk.Frame(self, bg=APP_COLORS["bg"])
        content.pack(fill="both", expand=True)
        content.grid_columnconfigure(0, weight=3)
        content.grid_columnconfigure(1, weight=2)
        content.grid_rowconfigure(0, weight=0)
        content.grid_rowconfigure(1, weight=1)

        top_left = _SectionPanel(content, title="Provider")
        top_left.grid(row=0, column=0, sticky="ew", padx=(0, 8), pady=(0, 8))
        self._build_api_panel(top_left.body)

        middle_left = _SectionPanel(content, title="Defaults")
        middle_left.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
        self._build_defaults_panel(middle_left.body)

        status_panel = _SectionPanel(content, title="Status")
        status_panel.grid(row=0, column=1, rowspan=2, sticky="nsew", padx=(8, 0))
        self._build_status_panel(status_panel.body)

    def _build_api_panel(self, parent: tk.Widget) -> None:
        row = tk.Frame(parent, bg=APP_COLORS["panel"])
        row.pack(fill="x", padx=10, pady=(8, 2))

        tk.Label(
            row,
            text="API Key",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["text"],
            width=12,
            anchor="w",
            font=(FONT_FAMILY, 9),
        ).pack(side="left")

        self.api_key_entry = ttk.Entry(row, textvariable=self.api_key_var, show="*")
        self.api_key_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))

        ttk.Button(row, text="Save", command=self._save).pack(side="left", padx=(0, 6))
        ttk.Button(row, text="Reload", command=self.refresh).pack(side="left")

        show_row = tk.Frame(parent, bg=APP_COLORS["panel"])
        show_row.pack(fill="x", padx=10, pady=(0, 8))
        ttk.Checkbutton(
            show_row,
            text="Show API key",
            variable=self.show_api_key_var,
            command=self._toggle_api_visibility,
        ).pack(side="left")

    def _build_defaults_panel(self, parent: tk.Widget) -> None:
        self._form_row(parent, "Country", self.country_var)
        self._form_row(parent, "Max Price / Number", self.max_price_var)

        toggle_row = tk.Frame(parent, bg=APP_COLORS["panel"])
        toggle_row.pack(fill="x", padx=10, pady=(6, 8))
        ttk.Checkbutton(
            toggle_row,
            text="Prefer cheapest",
            variable=self.prefer_cheapest_var,
        ).pack(side="left")

    def _build_status_panel(self, parent: tk.Widget) -> None:
        self.status_badge = tk.Label(
            parent,
            textvariable=self._status_text,
            bg=BADGE_TONES["warning"]["bg"],
            fg=BADGE_TONES["warning"]["fg"],
            padx=10,
            pady=4,
            font=(FONT_FAMILY, 9, "bold"),
            anchor="center",
        )
        self.status_badge.pack(anchor="w", padx=10, pady=(8, 10))

        _status_line(parent, "Current Balance", self._balance_text)
        _status_line(parent, "Last Checked", self._last_checked_text)

        buttons = tk.Frame(parent, bg=APP_COLORS["panel"])
        buttons.pack(fill="x", padx=10, pady=(10, 8))
        ttk.Button(buttons, text="Test Connection", command=self._test_connection).pack(side="left")
        ttk.Button(buttons, text="Check Balance", command=self._check_balance).pack(side="left", padx=(8, 0))

        tk.Label(
            parent,
            textvariable=self._status_note_text,
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["muted"],
            justify="left",
            anchor="w",
            wraplength=340,
            font=(FONT_FAMILY, 9),
        ).pack(fill="x", padx=10, pady=(4, 0))

    def _render_summary_cards(self) -> None:
        for child in self.cards_frame.winfo_children():
            child.destroy()

        balance_tone = "warning" if self._balance_text.get() == "-" else "success"
        cards = [
            ("Balance", self._balance_text.get(), "Latest value from Check Balance", balance_tone),
            ("Country", self.country_var.get().strip() or "-", "Global purchase default", "info"),
            ("Max Price", self.max_price_var.get().strip() or "-", "Max price per number", "info"),
        ]
        for idx, (title, value, subtitle, tone) in enumerate(cards):
            card = StatCard(self.cards_frame, title=title, value=value, subtitle=subtitle, tone=tone)
            card.grid(row=0, column=idx, sticky="nsew", padx=6, pady=6)
            self.cards_frame.grid_columnconfigure(idx, weight=1)

    def _toggle_api_visibility(self) -> None:
        self.api_key_entry.configure(show="" if self.show_api_key_var.get() else "*")

    def _collect_form_values(self) -> dict[str, object]:
        return {
            "api_key": self.api_key_var.get().strip(),
            "country": self.country_var.get().strip(),
            "max_price_per_number": self.max_price_var.get().strip(),
            "prefer_cheapest": bool(self.prefer_cheapest_var.get()),
        }

    def _save(self) -> None:
        result = self.service.save_form_state(self._collect_form_values())
        if not result.ok:
            self._set_status("Error", tone="danger")
            self._status_note_text.set("Save failed.")
            messagebox.showerror("5sim Save", "\n".join(result.errors))
            return

        self.refresh()
        self._status_note_text.set("Configuration saved.")
        messagebox.showinfo("5sim Save", "5sim defaults saved successfully.")

    def _test_connection(self) -> None:
        result = self.service.test_connection(self._collect_form_values())
        self._last_checked_text.set(result.checked_at)
        if result.balance is not None:
            self._balance_text.set(f"{result.balance:.3f}")
        if result.ok:
            self._set_status("Ready", tone="success")
            self._status_note_text.set(result.message)
            self._render_summary_cards()
            messagebox.showinfo("5sim Test Connection", result.message)
            return

        self._set_status("Error", tone="danger")
        self._status_note_text.set(result.message)
        self._render_summary_cards()
        messagebox.showerror("5sim Test Connection", result.message)

    def _check_balance(self) -> None:
        result = self.service.check_balance(self._collect_form_values())
        self._last_checked_text.set(result.checked_at)
        if result.balance is not None:
            self._balance_text.set(f"{result.balance:.3f}")
        if result.ok:
            self._set_status("Ready", tone="success")
            self._status_note_text.set(result.message)
            self._render_summary_cards()
            return

        self._set_status("Error", tone="danger")
        self._status_note_text.set(result.message)
        self._render_summary_cards()
        messagebox.showerror("5sim Balance", result.message)

    def _set_status(self, text: str, *, tone: str) -> None:
        palette = BADGE_TONES.get(tone, BADGE_TONES["neutral"])
        self._status_text.set(text)
        self.status_badge.configure(bg=palette["bg"], fg=palette["fg"])

    def _form_row(self, parent: tk.Widget, label: str, variable: tk.Variable) -> None:
        row = tk.Frame(parent, bg=APP_COLORS["panel"])
        row.pack(fill="x", padx=10, pady=4)

        tk.Label(
            row,
            text=label,
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["text"],
            width=18,
            anchor="w",
            font=(FONT_FAMILY, 9),
        ).pack(side="left")

        ttk.Entry(row, textvariable=variable).pack(side="left", fill="x", expand=True)


class _SectionPanel(tk.Frame):
    def __init__(self, parent: tk.Widget, *, title: str):
        super().__init__(
            parent,
            bg=APP_COLORS["panel"],
            highlightthickness=1,
            highlightbackground=APP_COLORS["border"],
            padx=0,
            pady=8,
        )
        tk.Label(
            self,
            text=title,
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["text"],
            anchor="w",
            font=(FONT_FAMILY, 10, "bold"),
        ).pack(fill="x", padx=10, pady=(0, 6))
        self.body = tk.Frame(self, bg=APP_COLORS["panel"])
        self.body.pack(fill="both", expand=True)


def _status_line(parent: tk.Widget, label: str, value_var: tk.StringVar) -> None:
    row = tk.Frame(parent, bg=APP_COLORS["panel"])
    row.pack(fill="x", padx=10, pady=2)

    tk.Label(
        row,
        text=f"{label}:",
        bg=APP_COLORS["panel"],
        fg=APP_COLORS["muted"],
        width=14,
        anchor="w",
        font=(FONT_FAMILY, 9, "bold"),
    ).pack(side="left")

    tk.Label(
        row,
        textvariable=value_var,
        bg=APP_COLORS["panel"],
        fg=APP_COLORS["text"],
        anchor="w",
        justify="left",
        font=(FONT_FAMILY, 9),
        wraplength=320,
    ).pack(side="left", fill="x", expand=True)


def _fmt_number(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return f"{float(value):.6f}".rstrip("0").rstrip(".")

