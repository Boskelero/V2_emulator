from __future__ import annotations

import tkinter as tk

from gui.theme import BADGE_TONES, FONT_FAMILY


class StatusBadge(tk.Label):
    def __init__(self, parent: tk.Widget, *, text: str, tone: str = "neutral"):
        palette = BADGE_TONES.get(tone, BADGE_TONES["neutral"])
        super().__init__(
            parent,
            text=str(text),
            bg=palette["bg"],
            fg=palette["fg"],
            padx=8,
            pady=2,
            font=(FONT_FAMILY, 8, "bold"),
        )


def tone_for_status(status: str) -> str:
    token = str(status or "").strip().lower()
    if token in {"done", "success", "complete", "completed", "configured", "ready", "running", "healthy"}:
        return "success"
    if token in {"warning", "partial", "pending", "paused", "stopped"}:
        return "warning"
    if token in {"failed", "error", "danger", "unhealthy"}:
        return "danger"
    if token in {"info", "template mode"}:
        return "info"
    return "neutral"

