from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from gui.state.view_models import TableColumnVM
from gui.theme import APP_COLORS, FONT_FAMILY


class TablePanel(tk.Frame):
    def __init__(
        self,
        parent: tk.Widget,
        title: str,
        *,
        columns: list[TableColumnVM],
        height: int = 10,
        selectmode: str = "browse",
    ):
        super().__init__(
            parent,
            bg=APP_COLORS["panel"],
            highlightthickness=1,
            highlightbackground=APP_COLORS["border"],
            padx=10,
            pady=10,
        )
        self.columns = columns
        self._row_data: dict[str, dict[str, str]] = {}

        tk.Label(
            self,
            text=title,
            bg=APP_COLORS["panel"],
            fg=APP_COLORS["text"],
            font=(FONT_FAMILY, 10, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        table_wrap = tk.Frame(self, bg=APP_COLORS["panel"])
        table_wrap.pack(fill="both", expand=True)

        col_ids = [col.key for col in columns]
        self.tree = ttk.Treeview(
            table_wrap,
            columns=col_ids,
            show="headings",
            height=height,
            selectmode=selectmode,
        )
        for col in columns:
            self.tree.heading(col.key, text=col.title)
            self.tree.column(col.key, width=col.width, anchor=col.anchor, stretch=True)

        y_scroll = ttk.Scrollbar(table_wrap, orient="vertical", command=self.tree.yview)
        x_scroll = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)
        self.tree.pack(side="left", fill="both", expand=True, in_=table_wrap)
        y_scroll.pack(side="right", fill="y")
        x_scroll.pack(fill="x", pady=(6, 0))

    def set_rows(self, rows: list[dict[str, str]]) -> None:
        self._row_data.clear()
        for item in self.tree.get_children():
            self.tree.delete(item)

        for row in rows:
            values = [row.get(col.key, "-") for col in self.columns]
            item_id = self.tree.insert("", "end", values=values)
            self._row_data[item_id] = dict(row)

    def get_selected_row(self) -> dict[str, str] | None:
        selected = self.tree.selection()
        if not selected:
            return None
        return self._row_data.get(selected[0])

    def get_selected_rows(self) -> list[dict[str, str]]:
        selected = self.tree.selection()
        if not selected:
            return []
        rows: list[dict[str, str]] = []
        for item_id in selected:
            row = self._row_data.get(item_id)
            if row is not None:
                rows.append(row)
        return rows

    def select_by(self, *, key: str, value: str) -> bool:
        target = str(value)
        for item_id, row in self._row_data.items():
            if str(row.get(key, "")) != target:
                continue
            self.tree.selection_set(item_id)
            self.tree.focus(item_id)
            self.tree.see(item_id)
            return True
        return False
