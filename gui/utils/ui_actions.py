from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Tuple

import tkinter as tk
from tkinter import messagebox


def copy_to_clipboard(widget: tk.Widget, text: str, *, label: str = "Value") -> None:
    if not text or text == "-":
        messagebox.showwarning("Copy", f"No {label.lower()} available to copy.")
        return
    widget.clipboard_clear()
    widget.clipboard_append(str(text))
    messagebox.showinfo("Copy", f"{label} copied to clipboard.")


def open_path_in_explorer(path_value: str | Path) -> Tuple[bool, str]:
    path = Path(path_value).expanduser().resolve()
    if not path.exists():
        return False, f"Path not found: {path}"
    try:
        os.startfile(str(path))  # type: ignore[attr-defined]
        return True, ""
    except Exception:
        try:
            subprocess.Popen(["explorer", str(path)])
            return True, ""
        except Exception as exc:
            return False, str(exc)

