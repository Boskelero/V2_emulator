from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, MutableMapping

try:  # Python 3.11+
    import tomllib  # type: ignore
except ModuleNotFoundError:  # pragma: no cover
    try:
        import tomli as tomllib  # type: ignore
    except ModuleNotFoundError:  # pragma: no cover
        tomllib = None  # type: ignore


DEFAULT_CONFIG_FILE = Path("config/fivesim.toml")


@dataclass(frozen=True)
class FiveSimConfig:
    api_key: str | None
    default_country: str
    default_service: str


def _read_toml(path: Path) -> dict[str, Any]:
    if tomllib is None or not path.exists():
        return {}
    content = path.read_bytes()
    if content.startswith(b"\xef\xbb\xbf"):
        content = content[3:]
    return tomllib.loads(content.decode("utf-8"))


def load_fivesim_config(
    *,
    env: Mapping[str, str] | MutableMapping[str, str] = None,
    config_path: Path | None = None,
) -> FiveSimConfig:
    env = env or {}
    data = _read_toml(config_path or DEFAULT_CONFIG_FILE)

    def _env(key: str, default: str) -> str:
        return env.get(key, "") or data.get(key.lower(), default) or default

    api_key = env.get("FIVESIM_API_KEY") or data.get("api_key")
    default_country = _env("FIVESIM_COUNTRY", "il")
    default_service = _env("FIVESIM_SERVICE", "telegram")

    return FiveSimConfig(api_key=api_key, default_country=default_country, default_service=default_service)

