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
    default_operator: str
    default_product: str
    base_url: str
    request_timeout: float
    max_retries: int
    max_price_per_number: float
    prefer_cheapest: bool


def _read_toml(path: Path) -> dict[str, Any]:
    if tomllib is None or not path.exists():
        return {}
    content = path.read_bytes()
    if content.startswith(b"\xef\xbb\xbf"):
        content = content[3:]
    return tomllib.loads(content.decode("utf-8"))


def _to_bool(value: Any, *, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return default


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
    default_country = _env("FIVESIM_COUNTRY", "netherlands")
    default_operator = _env("FIVESIM_OPERATOR", "any")
    default_product = _env("FIVESIM_SERVICE", "telegram")
    base_url = _env("FIVESIM_BASE_URL", "https://5sim.net")
    request_timeout = float(env.get("FIVESIM_TIMEOUT", data.get("timeout", 10.0)) or 10.0)
    max_retries = int(env.get("FIVESIM_MAX_RETRIES", data.get("max_retries", 3)) or 3)
    max_price_raw = env.get("FIVESIM_MAX_PRICE_PER_NUMBER", data.get("max_price_per_number", 2.5))
    max_price_per_number = float(max_price_raw or 2.5)
    prefer_cheapest = _to_bool(env.get("FIVESIM_PREFER_CHEAPEST", data.get("prefer_cheapest", True)), default=True)

    return FiveSimConfig(
        api_key=api_key,
        default_country=default_country,
        default_operator=default_operator,
        default_product=default_product,
        base_url=base_url.rstrip("/"),
        request_timeout=request_timeout,
        max_retries=max_retries,
        max_price_per_number=max_price_per_number,
        prefer_cheapest=prefer_cheapest,
    )
