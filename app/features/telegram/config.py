from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, MutableMapping

try:  # Python 3.11+
    import tomllib  # type: ignore
except ModuleNotFoundError:  # pragma: no cover - fallback for 3.10
    try:
        import tomli as tomllib  # type: ignore
    except ModuleNotFoundError:  # pragma: no cover
        tomllib = None  # type: ignore


DEFAULT_CONFIG_FILE = Path("config/telegram.toml")


@dataclass(frozen=True)
class TelegramConfig:
    package: str
    apk_path: Path
    proxy_list_path: Path
    launcher_activity: str | None


def _read_toml(path: Path) -> dict[str, Any]:
    if tomllib is None or not path.exists():
        return {}
    content = path.read_bytes()
    if content.startswith(b"\xef\xbb\xbf"):
        content = content[3:]
    return tomllib.loads(content.decode("utf-8"))  # type: ignore[arg-type]


def load_telegram_config(
    *,
    env: Mapping[str, str] | MutableMapping[str, str] = os.environ,
    config_path: Path | None = None,
) -> TelegramConfig:
    """Load Telegram settings from env + optional TOML file.

    Priority: explicit config file > env vars > defaults.
    """

    data = _read_toml(config_path or DEFAULT_CONFIG_FILE)

    def _env(key: str, default: str) -> str:
        return env.get(key, "") or data.get(key.lower(), default) or default

    package = _env("TELEGRAM_PACKAGE", "org.telegram.messenger")
    apk_path = Path(_env("TELEGRAM_APK", "config/telegram.apk"))
    proxy_list_path = Path(_env("TELEGRAM_PROXY_LIST", "app/features/proxy/proxy-list.txt"))
    launcher_activity = _env("TELEGRAM_LAUNCHER", data.get("launcher_activity", ""))

    return TelegramConfig(
        package=package,
        apk_path=apk_path,
        proxy_list_path=proxy_list_path,
        launcher_activity=launcher_activity or None,
    )
