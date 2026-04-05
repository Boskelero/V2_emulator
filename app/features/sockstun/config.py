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


DEFAULT_CONFIG_FILE = Path("config/sockstun.toml")


@dataclass(frozen=True)
class SockstunConfig:
    package: str
    package_filter: str
    apk_path: Path
    proxy_list_path: Path


def _read_toml(path: Path) -> dict[str, Any]:
    if tomllib is None:
        return {}
    if not path.exists():
        return {}
    with path.open("rb") as fh:
        return tomllib.load(fh)  # type: ignore[arg-type]


def load_sockstun_config(
    *,
    env: Mapping[str, str] | MutableMapping[str, str] = os.environ,
    config_path: Path | None = None,
) -> SockstunConfig:
    """Load Sockstun settings from env + optional TOML file.

    Priority: explicit config file > env vars > defaults.
    """
    data = _read_toml(config_path or DEFAULT_CONFIG_FILE)

    def _env(key: str, default: str) -> str:
        return env.get(key, "") or data.get(key.lower(), default) or default

    package = _env("SOCKSTUN_PACKAGE", "hev.sockstun")
    package_filter = _env("SOCKSTUN_PACKAGE_FILTER", "sockstun")
    apk_path = Path(_env("SOCKSTUN_APK", "config/sockstun.apk"))
    proxy_list_path = Path(_env("SOCKSTUN_PROXY_LIST", "app/features/proxy/proxy-list.txt"))

    return SockstunConfig(
        package=package,
        package_filter=package_filter,
        apk_path=apk_path,
        proxy_list_path=proxy_list_path,
    )
