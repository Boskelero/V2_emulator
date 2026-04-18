from __future__ import annotations

import tkinter as tk
from typing import Callable


class AppRouter:
    """Simple route manager for swapping page frames in the main content area."""

    def __init__(self, container: tk.Widget):
        self.container = container
        self._factories: dict[str, Callable[[tk.Widget], tk.Frame]] = {}
        self._frames: dict[str, tk.Frame] = {}
        self._current_route: str | None = None
        self._current_frame: tk.Frame | None = None
        self._on_change: Callable[[str], None] | None = None

    def register(self, route: str, factory: Callable[[tk.Widget], tk.Frame]) -> None:
        self._factories[route] = factory

    def set_on_change(self, callback: Callable[[str], None]) -> None:
        self._on_change = callback

    def navigate(self, route: str) -> None:
        if route not in self._factories:
            raise ValueError(f"Unknown route '{route}'")

        if self._current_frame is not None:
            self._current_frame.pack_forget()

        frame = self._frames.get(route)
        if frame is None:
            frame = self._factories[route](self.container)
            self._frames[route] = frame

        frame.pack(fill="both", expand=True)
        self._current_frame = frame
        self._current_route = route

        refresh = getattr(frame, "refresh", None)
        if callable(refresh):
            refresh()

        if self._on_change:
            self._on_change(route)

    @property
    def current_route(self) -> str | None:
        return self._current_route

