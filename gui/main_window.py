from __future__ import annotations

import tkinter as tk

from gui.router import AppRouter
from gui.state.dummy_data import DummyDataProvider
from gui.state.real_data import RealDataProvider
from gui.theme import APP_COLORS, apply_theme
from gui.views.accounts_view import AccountsView
from gui.views.dashboard_view import DashboardView
from gui.views.fivesim_view import FiveSimView
from gui.views.jobs_view import JobsView
from gui.views.logs_view import LogsView
from gui.views.proxies_view import ProxiesView
from gui.views.runtimes_view import RuntimesView
from gui.views.sessions_view import SessionsView
from gui.views.settings_view import SettingsView
from gui.utils.assets import apply_window_icon, load_app_logo
from gui.widgets.header import HeaderBar
from gui.widgets.sidebar import Sidebar


class MainWindow:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Automation Control Panel - Desktop GUI")
        self.root.geometry("1280x800")
        self.root.minsize(1120, 700)
        self._taskbar_icon = load_app_logo(self.root, max_size=64)
        apply_window_icon(self.root, icon_photo=self._taskbar_icon)
        self._app_logo = load_app_logo(self.root, max_size=38)

        apply_theme(root)
        self.data_provider = self._build_provider()
        self.nav_items = self.data_provider.get_nav_items()
        self.nav_lookup = {item.route: item.label for item in self.nav_items}

        self.root.grid_rowconfigure(0, weight=1)
        self.root.grid_columnconfigure(1, weight=1)

        self.sidebar = Sidebar(
            self.root,
            nav_items=self.nav_items,
            on_select=self._on_nav_selected,
            width=220,
        )
        self.sidebar.grid(row=0, column=0, sticky="nsw")

        main = tk.Frame(self.root, bg=APP_COLORS["bg"])
        main.grid(row=0, column=1, sticky="nsew")
        main.grid_rowconfigure(1, weight=1)
        main.grid_columnconfigure(0, weight=1)

        header_context = self.data_provider.get_header_context()
        self.header = HeaderBar(
            main,
            title=header_context.title,
            subtitle=header_context.subtitle,
            environment=header_context.environment,
            logo_image=self._app_logo,
        )
        self.header.grid(row=0, column=0, sticky="ew", padx=14, pady=(14, 8))

        content = tk.Frame(main, bg=APP_COLORS["bg"])
        content.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 14))

        self.router = AppRouter(content)
        self.router.set_on_change(self._on_route_changed)
        self._register_routes()

        default_route = self.nav_items[0].route if self.nav_items else "dashboard"
        self.router.navigate(default_route)

    def _build_provider(self):
        try:
            return RealDataProvider()
        except Exception:
            # Keep GUI usable even if an unexpected local parsing error occurs.
            return DummyDataProvider()

    def _register_routes(self) -> None:
        provider = self.data_provider
        self.router.register("dashboard", lambda parent: DashboardView(parent, provider))
        self.router.register("jobs", lambda parent: JobsView(parent, provider))
        self.router.register("accounts", lambda parent: AccountsView(parent, provider))
        self.router.register("proxies", lambda parent: ProxiesView(parent, provider))
        self.router.register("fivesim", lambda parent: FiveSimView(parent, provider))
        self.router.register("sessions", lambda parent: SessionsView(parent, provider))
        self.router.register("runtimes", lambda parent: RuntimesView(parent, provider))
        self.router.register("settings", lambda parent: SettingsView(parent, provider))
        self.router.register("logs", lambda parent: LogsView(parent, provider))

    def _on_nav_selected(self, route: str) -> None:
        self.router.navigate(route)

    def _on_route_changed(self, route: str) -> None:
        self.sidebar.set_active(route)
        section = self.nav_lookup.get(route, route.title())
        self.header.set_section(section)
