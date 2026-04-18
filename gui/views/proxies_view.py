from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from gui.state.view_models import GUIDataProvider, TableColumnVM
from gui.theme import APP_COLORS
from gui.utils.ui_actions import copy_to_clipboard
from gui.widgets.action_bar import ActionBar
from gui.widgets.stat_card import StatCard
from gui.widgets.table_panel import TablePanel


class ProxiesView(tk.Frame):
    def __init__(self, parent: tk.Widget, data_provider: GUIDataProvider):
        super().__init__(parent, bg=APP_COLORS["bg"])
        self.data_provider = data_provider
        self._all_rows: list[dict[str, str]] = []

        ActionBar(
            self,
            title="Proxies",
            note="Safe local proxy editor with explicit actions only.",
            actions=["Refresh", "Add One", "Paste Multiple", "Import File", "Delete Selected", "Copy Line"],
            action_map={
                "Refresh": self.refresh,
                "Add One": self._add_one,
                "Paste Multiple": self._add_multiple,
                "Import File": self._import_file,
                "Delete Selected": self._delete_selected,
                "Copy Line": self._copy_selected_line,
            },
            enabled=True,
        ).pack(fill="x", pady=(0, 8))

        controls = tk.Frame(self, bg=APP_COLORS["bg"])
        controls.pack(fill="x", pady=(0, 6))
        tk.Label(
            controls,
            text="Proxy View:",
            bg=APP_COLORS["bg"],
            fg=APP_COLORS["text"],
        ).pack(side="left", padx=(2, 6))

        self.view_choices = ["All Proxies", "SOCKS5", "HTTP"]
        self.view_var = tk.StringVar(value=self.view_choices[0])
        self.view_combo = ttk.Combobox(
            controls,
            textvariable=self.view_var,
            state="readonly",
            values=self.view_choices,
            width=18,
        )
        self.view_combo.pack(side="left")
        self.view_combo.bind("<<ComboboxSelected>>", lambda _event: self._on_view_changed())

        info = tk.Frame(self, bg=APP_COLORS["bg"])
        info.pack(fill="x", pady=(0, 6))
        self.pool_info_primary = tk.Label(
            info,
            text="View: -",
            bg=APP_COLORS["bg"],
            fg=APP_COLORS["text"],
            anchor="w",
            justify="left",
            font=("Consolas", 10, "bold"),
        )
        self.pool_info_primary.pack(fill="x")
        self.pool_info_format = tk.Label(
            info,
            text="Format: -",
            bg=APP_COLORS["bg"],
            fg=APP_COLORS["muted"],
            anchor="w",
            justify="left",
        )
        self.pool_info_format.pack(fill="x")
        self.pool_info_path = tk.Label(
            info,
            text="File(s): -",
            bg=APP_COLORS["bg"],
            fg=APP_COLORS["muted"],
            anchor="w",
            justify="left",
        )
        self.pool_info_path.pack(fill="x")

        filters = tk.Frame(self, bg=APP_COLORS["bg"])
        filters.pack(fill="x", pady=(0, 6))
        self.status_filter_var = tk.StringVar(value="All")
        self.auth_filter_var = tk.StringVar(value="All")
        self.host_filter_var = tk.StringVar(value="")

        tk.Label(filters, text="Status:", bg=APP_COLORS["bg"], fg=APP_COLORS["text"]).pack(side="left", padx=(2, 4))
        self.status_filter_combo = ttk.Combobox(
            filters,
            textvariable=self.status_filter_var,
            state="readonly",
            values=["All", "valid", "invalid"],
            width=10,
        )
        self.status_filter_combo.pack(side="left", padx=(0, 12))
        self.status_filter_combo.bind("<<ComboboxSelected>>", lambda _event: self._apply_filters())

        tk.Label(filters, text="Auth:", bg=APP_COLORS["bg"], fg=APP_COLORS["text"]).pack(side="left", padx=(0, 4))
        self.auth_filter_combo = ttk.Combobox(
            filters,
            textvariable=self.auth_filter_var,
            state="readonly",
            values=["All", "Auth only", "No-auth only"],
            width=12,
        )
        self.auth_filter_combo.pack(side="left", padx=(0, 12))
        self.auth_filter_combo.bind("<<ComboboxSelected>>", lambda _event: self._apply_filters())

        tk.Label(filters, text="Host Contains:", bg=APP_COLORS["bg"], fg=APP_COLORS["text"]).pack(side="left", padx=(0, 4))
        self.host_filter_entry = ttk.Entry(filters, textvariable=self.host_filter_var, width=24)
        self.host_filter_entry.pack(side="left", padx=(0, 8))
        self.host_filter_var.trace_add("write", lambda *_args: self._apply_filters())

        ttk.Button(filters, text="Clear Filters", command=self._clear_filters).pack(side="left")

        self.cards_frame = tk.Frame(self, bg=APP_COLORS["bg"])
        self.cards_frame.pack(fill="x")

        columns = [
            TableColumnVM("pool", "Pool", 90, "center"),
            TableColumnVM("host", "Host", 190),
            TableColumnVM("port", "Port", 80, "center"),
            TableColumnVM("username", "Username", 160),
            TableColumnVM("source", "Source", 150),
            TableColumnVM("status", "Status", 100, "center"),
            TableColumnVM("note", "Note / Validation", 280),
            TableColumnVM("raw_line", "Raw Proxy Line", 460),
        ]
        self.table = TablePanel(self, "Proxy Rows", columns=columns, height=14, selectmode="extended")
        self.table.pack(fill="both", expand=True, pady=(10, 0))

        self._update_pool_info()
        self.refresh()

    def refresh(self) -> None:
        entries = self.data_provider.get_proxy_entries()
        self._all_rows = []
        for proxy in entries:
            source_file = str(proxy.source_file or "").strip()
            source_name = Path(source_file).name if source_file else str(proxy.source)
            has_auth = bool(str(proxy.username or "").strip() not in {"", "-"})
            self._all_rows.append(
                {
                    "pool": str(proxy.pool),
                    "proxy_type": str(proxy.proxy_type),
                    "host": str(proxy.host),
                    "port": str(proxy.port),
                    "username": str(proxy.username),
                    "source": source_name,
                    "source_file": source_file,
                    "status": str(proxy.status),
                    "note": str(proxy.note),
                    "raw_line": str(proxy.raw_line),
                    "line_number": str(proxy.line_number),
                    "has_auth": "yes" if has_auth else "no",
                }
            )
        self._refresh_from_cached()

    def _refresh_from_cached(self) -> None:
        scoped_rows = self._rows_for_current_view()
        self._update_pool_info()
        self._render_cards(scoped_rows)
        self._apply_filters()

    def _on_view_changed(self) -> None:
        self._refresh_from_cached()

    def _current_view_key(self) -> str:
        token = str(self.view_var.get() or "").strip().upper()
        if token == "ALL PROXIES":
            return "ALL"
        if token == "SOCKS5":
            return "SOCKS5"
        if token == "HTTP":
            return "HTTP"
        return "ALL"

    def _rows_for_current_view(self) -> list[dict[str, str]]:
        key = self._current_view_key()
        if key == "ALL":
            return list(self._all_rows)
        return [row for row in self._all_rows if str(row.get("pool") or "") == key]

    def _resolve_write_pool(self, *, action_name: str) -> str | None:
        key = self._current_view_key()
        if key in {"SOCKS5", "HTTP"}:
            return key
        dialog = _PoolChoiceDialog(self, title=f"{action_name}: Choose Target Pool")
        self.wait_window(dialog)
        return dialog.result

    def _render_cards(self, rows: list[dict[str, str]]) -> None:
        for child in self.cards_frame.winfo_children():
            child.destroy()

        total_rows = len(rows)
        valid_rows = len([row for row in rows if str(row.get("status")).lower() == "valid"])
        invalid_rows = total_rows - valid_rows
        cards = [
            ("Total", str(total_rows), "Rows in current view", "info"),
            ("Valid", str(valid_rows), "Accepted by pool validation", "success"),
            ("Invalid", str(invalid_rows), "Invalid format rows", "warning"),
        ]
        for idx, (title, value, subtitle, tone) in enumerate(cards):
            card = StatCard(self.cards_frame, title=title, value=value, subtitle=subtitle, tone=tone)
            card.grid(row=0, column=idx, sticky="nsew", padx=6, pady=6)
            self.cards_frame.grid_columnconfigure(idx, weight=1)

    def _add_one(self) -> None:
        write_pool = self._resolve_write_pool(action_name="Add One")
        if not write_pool:
            return
        pool_info = self.data_provider.get_proxy_pool_info(write_pool)
        line = simpledialog.askstring(
            "Add Proxy",
            f"Add one proxy for {pool_info.get('pool', '-')}\nExpected: {pool_info.get('expected_format', '-')}",
            parent=self,
        )
        if line is None:
            return
        result = self.data_provider.add_proxies_from_text(line, write_pool)
        self._show_write_result("Add Proxy", result)

    def _add_multiple(self) -> None:
        write_pool = self._resolve_write_pool(action_name="Paste Multiple")
        if not write_pool:
            return
        pool_info = self.data_provider.get_proxy_pool_info(write_pool)
        dialog = _PasteDialog(self, expected_format=str(pool_info.get("expected_format") or "-"))
        self.wait_window(dialog)
        if not dialog.result:
            return
        result = self.data_provider.add_proxies_from_text(dialog.result, write_pool)
        self._show_write_result("Paste Proxies", result)

    def _import_file(self) -> None:
        write_pool = self._resolve_write_pool(action_name="Import File")
        if not write_pool:
            return
        path = filedialog.askopenfilename(
            title="Import Proxy File",
            filetypes=[("Text/CSV", "*.txt *.csv"), ("All files", "*.*")],
        )
        if not path:
            return
        result = self.data_provider.import_proxies_file(path, write_pool)
        self._show_write_result("Import Proxies", result)

    def _delete_selected(self) -> None:
        selected_rows = self.table.get_selected_rows()
        if not selected_rows:
            messagebox.showwarning("Proxies", "Select one or more proxy rows first.")
            return

        confirm = messagebox.askyesno(
            "Delete Proxies",
            f"Delete {len(selected_rows)} selected proxies?",
        )
        if not confirm:
            return

        grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
        for row in selected_rows:
            pool = str(row.get("pool") or "").upper()
            if pool in {"SOCKS5", "HTTP"}:
                grouped[pool].append(row)

        def _line_no(row: dict[str, str]) -> int:
            try:
                return int(str(row.get("line_number") or "0"))
            except ValueError:
                return 0

        deleted = 0
        errors: list[str] = []

        for pool, rows in grouped.items():
            for row in sorted(rows, key=_line_no, reverse=True):
                proxy = _row_to_proxy_row(row)
                result = self.data_provider.delete_proxy_entry(proxy)
                if int(getattr(result, "deleted", 0)) > 0:
                    deleted += int(getattr(result, "deleted", 0))
                else:
                    row_label = str(row.get("raw_line") or "-")
                    result_errors = list(getattr(result, "errors", []) or [])
                    if result_errors:
                        errors.append(f"{row_label}: {result_errors[0]}")
                    else:
                        errors.append(f"{row_label}: delete failed")

        self.refresh()
        details = [f"Requested: {len(selected_rows)}", f"Deleted: {deleted}", f"Errors: {len(errors)}"]
        if errors:
            details.append("")
            details.append("Error preview:")
            details.extend(errors[:8])
            if len(errors) > 8:
                details.append("...")
        messagebox.showinfo("Delete Proxies", "\n".join(details))

    def _copy_selected_line(self) -> None:
        rows = self.table.get_selected_rows()
        if not rows:
            messagebox.showwarning("Proxies", "Select a proxy row first.")
            return
        copy_to_clipboard(self, str(rows[0].get("raw_line") or ""), label="Proxy line")

    def _show_write_result(self, title: str, result) -> None:
        self.refresh()
        added = int(getattr(result, "added", 0))
        duplicates = int(getattr(result, "duplicates", 0))
        invalid_count = int(getattr(result, "invalid_count", 0))
        deleted = int(getattr(result, "deleted", 0))
        invalid_lines = list(getattr(result, "invalid_lines", []) or [])
        errors = list(getattr(result, "errors", []) or [])

        details = [
            f"Added: {added}",
            f"Duplicates skipped: {duplicates}",
            f"Invalid skipped: {invalid_count}",
            f"Deleted: {deleted}",
            f"Errors: {len(errors)}",
        ]
        if errors:
            details.append("")
            details.append("Errors:")
            details.extend(errors[:6])
        if invalid_lines:
            details.append("")
            details.append("Invalid line preview:")
            details.extend(invalid_lines[:8])
            if len(invalid_lines) > 8:
                details.append("...")
        messagebox.showinfo(title, "\n".join(details))

    def _update_pool_info(self) -> None:
        key = self._current_view_key()
        if key == "SOCKS5":
            info = self.data_provider.get_proxy_pool_info("SOCKS5")
            self.pool_info_primary.config(text=f"View: SOCKS5   File: {info.get('source_name', '-')}")
            self.pool_info_format.config(text=f"Format: {info.get('expected_format', '-')}")
            self.pool_info_path.config(text=f"Path: {info.get('source_file', '-')}")
            return
        if key == "HTTP":
            info = self.data_provider.get_proxy_pool_info("HTTP")
            self.pool_info_primary.config(text=f"View: HTTP   File: {info.get('source_name', '-')}")
            self.pool_info_format.config(text=f"Format: {info.get('expected_format', '-')}")
            self.pool_info_path.config(text=f"Path: {info.get('source_file', '-')}")
            return

        socks = self.data_provider.get_proxy_pool_info("SOCKS5")
        http = self.data_provider.get_proxy_pool_info("HTTP")
        self.pool_info_primary.config(text="View: All Proxies (SOCKS5 + HTTP)")
        self.pool_info_format.config(
            text=(
                f"SOCKS5: {socks.get('expected_format', '-')} | "
                f"HTTP: {http.get('expected_format', '-')}"
            )
        )
        self.pool_info_path.config(
            text=f"Files: {socks.get('source_name', '-')} , {http.get('source_name', '-')}"
        )

    def _clear_filters(self) -> None:
        self.status_filter_var.set("All")
        self.auth_filter_var.set("All")
        self.host_filter_var.set("")
        self._apply_filters()

    def _apply_filters(self) -> None:
        rows = self._rows_for_current_view()
        status_filter = str(self.status_filter_var.get() or "All").strip().lower()
        auth_filter = str(self.auth_filter_var.get() or "All").strip()
        host_filter = str(self.host_filter_var.get() or "").strip().lower()

        filtered: list[dict[str, str]] = []
        for row in rows:
            status = str(row.get("status") or "").lower()
            host = str(row.get("host") or "").lower()
            has_auth = str(row.get("has_auth") or "no") == "yes"

            if status_filter != "all" and status != status_filter:
                continue
            if auth_filter == "Auth only" and not has_auth:
                continue
            if auth_filter == "No-auth only" and has_auth:
                continue
            if host_filter and host_filter not in host:
                continue
            filtered.append(row)

        self.table.set_rows(filtered)


def _row_to_proxy_row(row: dict[str, str]):
    from gui.state.view_models import ProxyRowVM

    try:
        line_number = int(str(row.get("line_number") or "0"))
    except ValueError:
        line_number = 0

    return ProxyRowVM(
        source=str(row.get("source") or "-"),
        total=0,
        available=0,
        consumed=0,
        status=str(row.get("status") or "-"),
        last_check="-",
        pool=str(row.get("pool") or "SOCKS5"),
        proxy_type=str(row.get("proxy_type") or "-"),
        host=str(row.get("host") or "-"),
        port=str(row.get("port") or "-"),
        username=str(row.get("username") or "-"),
        raw_line=str(row.get("raw_line") or "-"),
        line_number=line_number,
        source_file=str(row.get("source_file") or "-"),
        note=str(row.get("note") or "-"),
    )


class _PasteDialog(tk.Toplevel):
    def __init__(self, parent: tk.Widget, *, expected_format: str):
        super().__init__(parent)
        self.result: str | None = None
        self.title("Paste Proxies")
        self.geometry("650x380")
        self.transient(parent.winfo_toplevel())
        self.grab_set()
        self.configure(bg=APP_COLORS["panel"])

        tk.Label(
            self,
            text=f"Paste one proxy per line:\n{expected_format}",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["text"],
            justify="left",
            anchor="w",
        ).pack(fill="x", padx=12, pady=(12, 8))

        self.text = tk.Text(self, height=14, bg=APP_COLORS["panel_alt"], fg=APP_COLORS["text"])
        self.text.pack(fill="both", expand=True, padx=12)

        buttons = tk.Frame(self, bg=APP_COLORS["panel"])
        buttons.pack(fill="x", padx=12, pady=12)
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="right", padx=4)
        ttk.Button(buttons, text="Save", command=self._on_save).pack(side="right")

    def _on_save(self) -> None:
        content = self.text.get("1.0", "end").strip()
        self.result = content or None
        self.destroy()


class _PoolChoiceDialog(tk.Toplevel):
    def __init__(self, parent: tk.Widget, *, title: str):
        super().__init__(parent)
        self.result: str | None = None
        self.title(title)
        self.geometry("360x170")
        self.transient(parent.winfo_toplevel())
        self.grab_set()
        self.configure(bg=APP_COLORS["panel"])

        tk.Label(
            self,
            text="Choose target pool for this write action:",
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["text"],
            anchor="w",
            justify="left",
        ).pack(fill="x", padx=12, pady=(12, 8))

        self.choice_var = tk.StringVar(value="SOCKS5")
        self.combo = ttk.Combobox(
            self,
            textvariable=self.choice_var,
            state="readonly",
            values=["SOCKS5", "HTTP"],
            width=16,
        )
        self.combo.pack(padx=12, pady=(0, 10), anchor="w")

        buttons = tk.Frame(self, bg=APP_COLORS["panel"])
        buttons.pack(fill="x", padx=12, pady=(6, 12))
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="right", padx=4)
        ttk.Button(buttons, text="Continue", command=self._on_continue).pack(side="right")

    def _on_continue(self) -> None:
        value = str(self.choice_var.get() or "").strip().upper()
        if value in {"SOCKS5", "HTTP"}:
            self.result = value
        self.destroy()
