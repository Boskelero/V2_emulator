from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any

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
        self.country_search_var = tk.StringVar()
        self.show_all_countries_var = tk.BooleanVar(value=False)
        self.max_price_var = tk.StringVar()
        self.prefer_cheapest_var = tk.BooleanVar(value=True)
        self.show_api_key_var = tk.BooleanVar(value=False)
        self._dirty_text = tk.StringVar(value="Saved")
        self._saved_signature: tuple[str, str, str, bool] | None = None
        self._is_dirty = False
        self._suspend_dirty_tracking = False

        self._status_text = tk.StringVar(value="Not configured")
        self._balance_text = tk.StringVar(value="-")
        self._last_checked_text = tk.StringVar(value="-")
        self._status_note_text = tk.StringVar(value="Global 5sim defaults used by the automation workflow.")
        self._match_selected_country_text = tk.StringVar(value="-")
        self._match_expected_code_text = tk.StringVar(value="-")
        self._match_socks_text = tk.StringVar(value="-")
        self._match_http_text = tk.StringVar(value="-")
        self._match_status_text = tk.StringVar(value="Unknown country mapping")
        self._market_selected_country_text = tk.StringVar(value="-")
        self._market_product_text = tk.StringVar(value="Telegram")
        self._market_availability_text = tk.StringVar(value="-")
        self._market_cheapest_text = tk.StringVar(value="-")
        self._market_highest_text = tk.StringVar(value="-")
        self._market_operators_text = tk.StringVar(value="-")
        self._market_total_stock_text = tk.StringVar(value="-")
        self._market_status_text = tk.StringVar(value="Not checked")
        self._country_key_to_label: dict[str, str] = {}
        self._country_no_results_text = tk.StringVar(value="")
        self._selected_country_text = tk.StringVar(value="-")
        self._saved_country_text = tk.StringVar(value="-")
        self._search_placeholder_text = "Search country..."
        self._search_placeholder_active = False
        self._country_list_items: list[Any] = []
        self._suspend_country_ui_updates = False

        self._build_layout()
        self._bind_form_traces()
        self.refresh()

    def refresh(self) -> None:
        state = self.service.load_form_state()
        self._suspend_dirty_tracking = True
        self._suspend_country_ui_updates = True
        try:
            self.api_key_var.set(state.api_key)
            self.country_var.set(state.country)
            self.max_price_var.set(_fmt_number(state.max_price_per_number))
            self.prefer_cheapest_var.set(bool(state.prefer_cheapest))
            self._set_search_placeholder()
            country_notice = self._refresh_country_options(clear_search=True)
            self._update_selected_country_display()
        finally:
            self._suspend_dirty_tracking = False
            self._suspend_country_ui_updates = False

        self._balance_text.set("-")
        self._last_checked_text.set("-")
        if country_notice:
            self._status_note_text.set(f"Loaded from disk. {country_notice}")
        else:
            self._status_note_text.set("Loaded from disk.")

        status, tone = self.service.status_for(self._collect_form_values())
        self._set_status(status, tone=tone)
        self._render_summary_cards()
        self._refresh_country_match_summary()
        self._reset_market_check_display()
        self._saved_signature = self._build_signature(self._collect_form_values())
        self._update_saved_country_display()
        self._refresh_dirty_state()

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

        show_row = tk.Frame(parent, bg=APP_COLORS["panel"])
        show_row.pack(fill="x", padx=10, pady=(0, 8))
        ttk.Checkbutton(
            show_row,
            text="Show API key",
            variable=self.show_api_key_var,
            command=self._toggle_api_visibility,
        ).pack(side="left")
        self.dirty_badge = tk.Label(
            show_row,
            textvariable=self._dirty_text,
            bg=BADGE_TONES["neutral"]["bg"],
            fg=BADGE_TONES["neutral"]["fg"],
            padx=8,
            pady=2,
            font=(FONT_FAMILY, 8, "bold"),
            anchor="center",
        )
        self.dirty_badge.pack(side="right")

    def _build_defaults_panel(self, parent: tk.Widget) -> None:
        selected_row = tk.Frame(parent, bg=APP_COLORS["panel"])
        selected_row.pack(fill="x", padx=10, pady=(4, 2))
        tk.Label(
            selected_row,
            text="Selected Country",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["text"],
            width=18,
            anchor="w",
            font=(FONT_FAMILY, 9, "bold"),
        ).pack(side="left")
        tk.Label(
            selected_row,
            textvariable=self._selected_country_text,
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["accent"],
            anchor="w",
            justify="left",
            font=(FONT_FAMILY, 9, "bold"),
        ).pack(side="left", fill="x", expand=True)

        saved_row = tk.Frame(parent, bg=APP_COLORS["panel"])
        saved_row.pack(fill="x", padx=10, pady=(0, 4))
        tk.Label(
            saved_row,
            text="Saved Country",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["muted"],
            width=18,
            anchor="w",
            font=(FONT_FAMILY, 8, "bold"),
        ).pack(side="left")
        tk.Label(
            saved_row,
            textvariable=self._saved_country_text,
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["muted"],
            anchor="w",
            justify="left",
            font=(FONT_FAMILY, 8),
        ).pack(side="left", fill="x", expand=True)

        search_row = tk.Frame(parent, bg=APP_COLORS["panel"])
        search_row.pack(fill="x", padx=10, pady=(2, 4))
        tk.Label(
            search_row,
            text="Search",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["text"],
            width=18,
            anchor="w",
            font=(FONT_FAMILY, 9),
        ).pack(side="left")
        self.country_search_entry = tk.Entry(
            search_row,
            textvariable=self.country_search_var,
            bg=APP_COLORS["panel_alt"],
            fg=APP_COLORS["text"],
            insertbackground=APP_COLORS["text"],
            relief="solid",
            highlightthickness=1,
            highlightbackground=APP_COLORS["border"],
            highlightcolor=APP_COLORS["accent"],
        )
        self.country_search_entry.pack(side="left", fill="x", expand=True)
        self.country_search_entry.bind("<FocusIn>", self._on_country_search_focus_in)
        self.country_search_entry.bind("<FocusOut>", self._on_country_search_focus_out)
        self.country_search_entry.bind("<KeyRelease>", self._on_country_search_input)
        self.country_search_entry.bind("<Down>", self._focus_country_list)
        self.country_search_entry.bind("<Up>", self._focus_country_list)
        self.country_search_entry.bind("<Return>", self._on_country_search_enter)

        list_row = tk.Frame(parent, bg=APP_COLORS["panel"])
        list_row.pack(fill="both", expand=True, padx=10, pady=(0, 4))
        self.country_listbox = tk.Listbox(
            list_row,
            height=12,
            activestyle="none",
            selectmode="browse",
            exportselection=False,
            bg=APP_COLORS["panel_alt"],
            fg=APP_COLORS["text"],
            selectbackground=APP_COLORS["accent"],
            selectforeground=APP_COLORS["text"],
            highlightthickness=1,
            highlightbackground=APP_COLORS["border"],
            highlightcolor=APP_COLORS["accent"],
        )
        self.country_listbox.pack(side="left", fill="both", expand=True)
        country_scrollbar = ttk.Scrollbar(list_row, orient="vertical", command=self.country_listbox.yview)
        country_scrollbar.pack(side="right", fill="y")
        self.country_listbox.configure(yscrollcommand=country_scrollbar.set)
        self.country_listbox.bind("<ButtonRelease-1>", self._on_country_list_click)
        self.country_listbox.bind("<Double-Button-1>", self._on_country_list_click)
        self.country_listbox.bind("<Return>", self._on_country_list_enter)

        tk.Label(
            parent,
            textvariable=self._country_no_results_text,
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["muted"],
            anchor="w",
            justify="left",
            font=(FONT_FAMILY, 8),
        ).pack(fill="x", padx=10, pady=(0, 2))

        country_filter_row = tk.Frame(parent, bg=APP_COLORS["panel"])
        country_filter_row.pack(fill="x", padx=10, pady=(0, 6))
        ttk.Checkbutton(
            country_filter_row,
            text="Show all countries",
            variable=self.show_all_countries_var,
            command=self._on_show_all_countries_toggled,
        ).pack(side="left")
        tk.Label(
            country_filter_row,
            text="Default shows countries with Telegram stock.",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["muted"],
            anchor="w",
            font=(FONT_FAMILY, 8),
        ).pack(side="left", padx=(10, 0))

        self._form_row(parent, "Max Price / Number", self.max_price_var, prefix_text="$")

        toggle_row = tk.Frame(parent, bg=APP_COLORS["panel"])
        toggle_row.pack(fill="x", padx=10, pady=(6, 8))
        ttk.Checkbutton(
            toggle_row,
            text="Prefer cheapest",
            variable=self.prefer_cheapest_var,
        ).pack(side="left")

        actions_row = tk.Frame(parent, bg=APP_COLORS["panel"])
        actions_row.pack(fill="x", padx=10, pady=(10, 2))
        self.save_button = ttk.Button(actions_row, text="Save", style="Primary.TButton", command=self._save)
        self.save_button.pack(side="left")
        self.reload_button = ttk.Button(actions_row, text="Reload", style="Secondary.TButton", command=self._reload_from_disk)
        self.reload_button.pack(side="left", padx=(8, 0))

        tk.Label(
            parent,
            text="Applies to all 5sim settings on this form.",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["muted"],
            anchor="w",
            font=(FONT_FAMILY, 8),
        ).pack(fill="x", padx=10, pady=(0, 2))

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

        ttk.Separator(parent, orient="horizontal").pack(fill="x", padx=10, pady=(10, 8))
        tk.Label(
            parent,
            text="Country Match",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["text"],
            font=(FONT_FAMILY, 9, "bold"),
            anchor="w",
        ).pack(fill="x", padx=10, pady=(0, 4))

        self.match_status_badge = tk.Label(
            parent,
            textvariable=self._match_status_text,
            bg=BADGE_TONES["warning"]["bg"],
            fg=BADGE_TONES["warning"]["fg"],
            padx=10,
            pady=3,
            font=(FONT_FAMILY, 8, "bold"),
            anchor="center",
        )
        self.match_status_badge.pack(anchor="w", padx=10, pady=(0, 6))

        _status_line(parent, "Selected Country", self._match_selected_country_text)
        _status_line(parent, "Expected Proxy Code", self._match_expected_code_text)
        _status_line(parent, "SOCKS5 Matches", self._match_socks_text)
        _status_line(parent, "HTTP Matches", self._match_http_text)

        ttk.Separator(parent, orient="horizontal").pack(fill="x", padx=10, pady=(10, 8))
        tk.Label(
            parent,
            text="Market Check",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["text"],
            font=(FONT_FAMILY, 9, "bold"),
            anchor="w",
        ).pack(fill="x", padx=10, pady=(0, 4))

        self.market_status_badge = tk.Label(
            parent,
            textvariable=self._market_status_text,
            bg=BADGE_TONES["neutral"]["bg"],
            fg=BADGE_TONES["neutral"]["fg"],
            padx=10,
            pady=3,
            font=(FONT_FAMILY, 8, "bold"),
            anchor="center",
        )
        self.market_status_badge.pack(anchor="w", padx=10, pady=(0, 6))

        ttk.Button(parent, text="Check Market", command=self._check_market).pack(anchor="w", padx=10, pady=(0, 6))
        _status_line(parent, "Selected Country", self._market_selected_country_text)
        _status_line(parent, "Product", self._market_product_text)
        _status_line(parent, "Availability", self._market_availability_text)
        _status_line(parent, "Cheapest Price", self._market_cheapest_text)
        _status_line(parent, "Highest Price", self._market_highest_text)
        _status_line(parent, "Operators w/ Stock", self._market_operators_text)
        _status_line(parent, "Total Stock", self._market_total_stock_text)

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
            ("Country", self._selected_country_label(), "Global purchase default", "info"),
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

    def _reload_from_disk(self) -> None:
        self.refresh()
        self._status_note_text.set("Reloaded from disk.")

    def _test_connection(self) -> None:
        result = self.service.test_connection(self._collect_form_values())
        self._last_checked_text.set(result.checked_at)
        if result.balance is not None:
            self._balance_text.set(f"{result.balance:.3f}")
        if result.ok:
            self._set_status("Ready", tone="success")
            self._status_note_text.set(result.message)
            self._render_summary_cards()
            self._refresh_country_match_summary()
            messagebox.showinfo("5sim Test Connection", result.message)
            return

        self._set_status("Error", tone="danger")
        self._status_note_text.set(result.message)
        self._render_summary_cards()
        self._refresh_country_match_summary()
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
            self._refresh_country_match_summary()
            return

        self._set_status("Error", tone="danger")
        self._status_note_text.set(result.message)
        self._render_summary_cards()
        self._refresh_country_match_summary()
        messagebox.showerror("5sim Balance", result.message)

    def _check_market(self) -> None:
        summary = self.service.get_country_market_summary(self.country_var.get().strip())
        self._market_selected_country_text.set(self._country_label_for_key(summary.country or ""))
        self._market_product_text.set("Telegram")

        if summary.error_message:
            self._market_availability_text.set("-")
            self._market_cheapest_text.set("-")
            self._market_highest_text.set("-")
            self._market_operators_text.set("-")
            self._market_total_stock_text.set("-")
            self._set_market_status("Check failed", tone="danger")
            self._status_note_text.set(summary.error_message)
            messagebox.showerror("5sim Market Check", summary.error_message)
            return

        self._market_operators_text.set(str(summary.operators_with_stock))
        self._market_total_stock_text.set(str(summary.total_stock))
        self._market_cheapest_text.set(_fmt_optional_price(summary.cheapest_price))
        self._market_highest_text.set(_fmt_optional_price(summary.highest_price))

        if summary.operators_with_stock <= 0:
            self._market_availability_text.set("No")
            self._set_market_status("No stock", tone="warning")
        elif summary.total_stock < 10:
            self._market_availability_text.set("Yes")
            self._set_market_status("Low stock", tone="warning")
        else:
            self._market_availability_text.set("Yes")
            self._set_market_status("Available", tone="success")

        self._status_note_text.set("Market check updated.")

    def _set_status(self, text: str, *, tone: str) -> None:
        palette = BADGE_TONES.get(tone, BADGE_TONES["neutral"])
        self._status_text.set(text)
        self.status_badge.configure(bg=palette["bg"], fg=palette["fg"])

    def _set_market_status(self, text: str, *, tone: str) -> None:
        palette = BADGE_TONES.get(tone, BADGE_TONES["neutral"])
        self._market_status_text.set(text)
        self.market_status_badge.configure(bg=palette["bg"], fg=palette["fg"])

    def _reset_market_check_display(self) -> None:
        self._market_selected_country_text.set(self._selected_country_label())
        self._market_product_text.set("Telegram")
        self._market_availability_text.set("-")
        self._market_cheapest_text.set("-")
        self._market_highest_text.set("-")
        self._market_operators_text.set("-")
        self._market_total_stock_text.set("-")
        self._set_market_status("Not checked", tone="neutral")

    def _refresh_country_match_summary(self) -> None:
        summary = self.service.country_match_summary(self._collect_form_values())
        self._match_selected_country_text.set(self._country_label_for_key(summary.selected_country))
        self._match_expected_code_text.set(summary.expected_proxy_code)
        self._match_socks_text.set(f"{summary.socks5_matches} / {summary.socks5_total_scanned}")
        self._match_http_text.set(f"{summary.http_matches} / {summary.http_total_scanned}")
        self._match_status_text.set(summary.status)
        palette = BADGE_TONES.get(summary.tone, BADGE_TONES["neutral"])
        self.match_status_badge.configure(bg=palette["bg"], fg=palette["fg"])

    def _on_country_search_focus_in(self, _event=None) -> None:
        self._clear_search_placeholder()

    def _on_country_search_focus_out(self, _event=None) -> None:
        self._set_search_placeholder()

    def _on_country_search_input(self, _event=None) -> None:
        if self._suspend_country_ui_updates or self._search_placeholder_active:
            return
        self._refresh_country_options()

    def _on_country_search_enter(self, _event=None):
        self._select_country_from_list()
        return "break"

    def _focus_country_list(self, _event=None):
        if not self._country_list_items:
            return "break"
        self.country_listbox.focus_set()
        selected = self.country_listbox.curselection()
        if selected:
            index = int(selected[0])
        else:
            index = 0
        self.country_listbox.selection_clear(0, tk.END)
        self.country_listbox.selection_set(index)
        self.country_listbox.activate(index)
        self.country_listbox.see(index)
        return "break"

    def _on_country_list_click(self, _event=None):
        self._select_country_from_list()
        return "break"

    def _on_country_list_enter(self, _event=None):
        self._select_country_from_list()
        return "break"

    def _select_country_from_list(self) -> None:
        if not self._country_list_items:
            return
        selected = self.country_listbox.curselection()
        if not selected:
            return
        index = int(selected[0])
        if index < 0 or index >= len(self._country_list_items):
            return
        option = self._country_list_items[index]
        self._select_country_option(option)

    def _select_country_option(self, option: Any) -> None:
        key = str(getattr(option, "key", "") or "").strip()
        if not key:
            return
        self._country_key_to_label[key] = str(getattr(option, "title", "") or key).strip() or key
        self.country_var.set(key)
        self._refresh_country_options(clear_search=True)

    def _on_show_all_countries_toggled(self) -> None:
        self._refresh_country_options(clear_search=True)

    def _on_country_changed(self, *_args) -> None:
        if not self.winfo_exists() or self._suspend_country_ui_updates:
            return
        self._update_selected_country_display()
        self._refresh_country_match_summary()
        self._reset_market_check_display()

    def _bind_form_traces(self) -> None:
        self.api_key_var.trace_add("write", self._on_form_field_changed)
        self.country_var.trace_add("write", self._on_country_changed)
        self.country_var.trace_add("write", self._on_form_field_changed)
        self.max_price_var.trace_add("write", self._on_form_field_changed)
        self.prefer_cheapest_var.trace_add("write", self._on_form_field_changed)

    def _on_form_field_changed(self, *_args) -> None:
        if self._suspend_dirty_tracking:
            return
        self._refresh_dirty_state()

    def _refresh_dirty_state(self) -> None:
        current = self._build_signature(self._collect_form_values())
        dirty = self._saved_signature is not None and current != self._saved_signature
        self._is_dirty = bool(dirty)

        if self._is_dirty:
            palette = BADGE_TONES.get("warning", BADGE_TONES["neutral"])
            self._dirty_text.set("Unsaved changes")
            self.save_button.state(["!disabled"])
        else:
            palette = BADGE_TONES.get("neutral", BADGE_TONES["warning"])
            self._dirty_text.set("Saved")
            self.save_button.state(["disabled"])

        self.dirty_badge.configure(bg=palette["bg"], fg=palette["fg"])

    def _build_signature(self, raw: dict[str, object]) -> tuple[str, str, str, bool]:
        api_key = str(raw.get("api_key", "") or "").strip()
        country = str(raw.get("country", "") or "").strip()
        max_price = self._normalize_price_text(raw.get("max_price_per_number", ""))
        prefer = bool(raw.get("prefer_cheapest", False))
        return (api_key, country, max_price, prefer)

    def _normalize_price_text(self, value: object) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        try:
            return _fmt_number(float(text))
        except Exception:
            return text

    def _form_row(
        self,
        parent: tk.Widget,
        label: str,
        variable: tk.Variable,
        *,
        prefix_text: str = "",
    ) -> None:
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

        if prefix_text:
            tk.Label(
                row,
                text=prefix_text,
                bg=APP_COLORS["panel"],
                fg=APP_COLORS["muted"],
                anchor="w",
                font=(FONT_FAMILY, 9, "bold"),
                width=2,
            ).pack(side="left")

        ttk.Entry(row, textvariable=variable).pack(side="left", fill="x", expand=True)

    def _refresh_country_options(self, *, clear_search: bool = False) -> str:
        if clear_search:
            self._clear_country_search_input()

        all_options, all_notice = self.service.load_country_options(
            force_refresh=False,
            show_all=True,
            search_query="",
            selected_country=self.country_var.get().strip(),
        )
        for option in all_options:
            key = str(getattr(option, "key", "") or "").strip()
            if not key:
                continue
            title = str(getattr(option, "title", "") or key).strip() or key
            self._country_key_to_label[key] = title

        options, country_notice = self.service.load_country_options(
            force_refresh=False,
            show_all=bool(self.show_all_countries_var.get()),
            search_query=self._current_search_query(),
            selected_country=self.country_var.get().strip(),
        )
        self._render_country_list(options)
        self._update_selected_country_display()

        notices = [text for text in {str(all_notice or "").strip(), str(country_notice or "").strip()} if text]
        return " ".join(notices).strip()

    def _render_country_list(self, options: list[Any]) -> None:
        selected_key = self.country_var.get().strip()
        self._country_list_items = list(options or [])
        self.country_listbox.delete(0, tk.END)
        selected_index = -1

        for idx, option in enumerate(self._country_list_items):
            key = str(getattr(option, "key", "") or "").strip()
            title = str(getattr(option, "title", "") or key).strip() or key
            self.country_listbox.insert(tk.END, title)
            if key and key == selected_key:
                selected_index = idx

        if self._country_list_items:
            if selected_index < 0:
                selected_index = 0
            self.country_listbox.selection_clear(0, tk.END)
            self.country_listbox.selection_set(selected_index)
            self.country_listbox.activate(selected_index)
            self.country_listbox.see(selected_index)
            self._country_no_results_text.set("")
            return

        if self._current_search_query():
            self._country_no_results_text.set("No countries match your search.")
        elif bool(self.show_all_countries_var.get()):
            self._country_no_results_text.set("No countries found.")
        else:
            self._country_no_results_text.set("No countries with Telegram stock right now.")

    def _clear_country_search_input(self) -> None:
        self.country_search_var.set("")
        self._set_search_placeholder()

    def _set_search_placeholder(self) -> None:
        if not hasattr(self, "country_search_entry"):
            return
        current = self.country_search_var.get().strip()
        if current:
            return
        self._search_placeholder_active = True
        self.country_search_var.set(self._search_placeholder_text)
        self.country_search_entry.configure(fg=APP_COLORS["muted"])

    def _clear_search_placeholder(self) -> None:
        if not hasattr(self, "country_search_entry"):
            return
        if not self._search_placeholder_active:
            return
        self._search_placeholder_active = False
        self.country_search_var.set("")
        self.country_search_entry.configure(fg=APP_COLORS["text"])

    def _current_search_query(self) -> str:
        if self._search_placeholder_active:
            return ""
        return self.country_search_var.get().strip()

    def _update_selected_country_display(self) -> None:
        self._selected_country_text.set(self._selected_country_display_text())

    def _update_saved_country_display(self) -> None:
        saved_key = ""
        if self._saved_signature:
            saved_key = str(self._saved_signature[1] or "").strip()
        if not saved_key:
            self._saved_country_text.set("-")
            return
        self._saved_country_text.set(self._country_display_from_key(saved_key))

    def _country_label_for_key(self, value: str) -> str:
        key = str(value or "").strip()
        if not key:
            return "-"
        if key == "-":
            return "-"
        normalized = key.lower()
        return self._country_key_to_label.get(key) or self._country_key_to_label.get(normalized) or key

    def _selected_country_label(self) -> str:
        return self._country_label_for_key(self.country_var.get())

    def _selected_country_display_text(self) -> str:
        key = str(self.country_var.get() or "").strip()
        return self._country_display_from_key(key)

    def _country_display_from_key(self, key: str) -> str:
        key = str(key or "").strip()
        if not key:
            return "-"
        label = self._country_label_for_key(key)
        if label and label != "-" and label.lower() != key.lower():
            return f"{label} ({key})"
        return label or key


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


def _fmt_optional_price(value: float | None) -> str:
    if value is None:
        return "-"
    if float(value).is_integer():
        return str(int(value))
    return f"{float(value):.6f}".rstrip("0").rstrip(".")
