from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from app.core.config import ConfigLoadError, load_config
from app.core.env import load_env_file
from gui.services.common import project_path


class SettingsDataService:
    def __init__(self):
        self.project_root = project_path(".")
        self.settings_path = project_path("config/settings.toml")
        self.fivesim_path = project_path("config/fivesim.toml")
        self.sockstun_path = project_path("config/sockstun.toml")
        self.telegram_path = project_path("config/telegram.toml")
        self.env_path = project_path(".env")
        self.logs_dir = project_path("logs")
        self.accounts_dir = project_path("data/accounts")
        self.runtime_dir = project_path("data/runtime")
        self.sessions_dir = project_path("sessions")

    def load_settings(self) -> list[dict[str, Any]]:
        load_env_file()
        rows: list[dict[str, Any]] = []

        rows.append(
            {"key": "CLI Entrypoint", "value": "main.py", "note": "CLI remains source of truth"}
        )
        rows.append(
            {"key": "Project Root", "value": str(self.project_root), "note": "GUI reads data from this workspace"}
        )
        rows.append(
            {"key": "Settings TOML", "value": str(self.settings_path), "note": self._exists_note(self.settings_path)}
        )
        rows.append(
            {"key": "FiveSim TOML", "value": str(self.fivesim_path), "note": self._exists_note(self.fivesim_path)}
        )
        rows.append(
            {"key": "Sockstun TOML", "value": str(self.sockstun_path), "note": self._exists_note(self.sockstun_path)}
        )
        rows.append(
            {"key": "Telegram TOML", "value": str(self.telegram_path), "note": self._exists_note(self.telegram_path)}
        )
        rows.append(
            {"key": ".env", "value": str(self.env_path), "note": self._exists_note(self.env_path)}
        )
        rows.append(
            {
                "key": "LDPLAYER_TEMPLATE",
                "value": os.getenv("LDPLAYER_TEMPLATE", "LDPlayer_template"),
                "note": "Environment value",
            }
        )

        try:
            cfg = load_config()
            rows.extend(
                [
                    {
                        "key": "ADB Executable",
                        "value": str(cfg.adb.executable),
                        "note": "From config/env override",
                    },
                    {
                        "key": "LDPlayer Console",
                        "value": str(cfg.ldplayer.console_path),
                        "note": "From config/env override",
                    },
                    {
                        "key": "Default Instance",
                        "value": str(cfg.ldplayer.default_instance),
                        "note": "From config/env override",
                    },
                    {
                        "key": "Log File",
                        "value": str(cfg.logging.file_path),
                        "note": "Main automation log",
                    },
                ]
            )
        except ConfigLoadError as exc:
            rows.append({"key": "Config Load", "value": "error", "note": str(exc)})

        rows.extend(
            [
                {"key": "Accounts Dir", "value": str(self.accounts_dir), "note": self._count_note(self.accounts_dir)},
                {"key": "Runtime Dir", "value": str(self.runtime_dir), "note": self._count_note(self.runtime_dir)},
                {"key": "Sessions Dir", "value": str(self.sessions_dir), "note": self._count_note(self.sessions_dir)},
                {"key": "Logs Dir", "value": str(self.logs_dir), "note": self._count_note(self.logs_dir)},
            ]
        )
        return rows

    def _exists_note(self, path: Path) -> str:
        return "exists" if path.exists() else "missing"

    def _count_note(self, path: Path) -> str:
        if not path.exists():
            return "missing"
        if path.is_file():
            return f"file ({path.stat().st_size} bytes)"
        count = len([p for p in path.rglob("*") if p.is_file()])
        return f"{count} file(s)"

