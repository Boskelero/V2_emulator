from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Any, Mapping, MutableMapping

try:  # Python 3.11+
    import tomllib  # type: ignore
except ModuleNotFoundError:  # pragma: no cover
    try:
        import tomli as tomllib  # type: ignore
    except ModuleNotFoundError:  # pragma: no cover
        tomllib = None  # type: ignore


PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG_FILE = (PROJECT_ROOT / "config" / "fivesim.toml").resolve()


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


def _to_float(value: Any, *, default: float) -> float:
    try:
        return float(value)
    except Exception:
        return float(default)


def _to_int(value: Any, *, default: int) -> int:
    try:
        return int(value)
    except Exception:
        return int(default)


def load_fivesim_config(
    *,
    env: Mapping[str, str] | MutableMapping[str, str] = None,
    config_path: Path | None = None,
) -> FiveSimConfig:
    env = env if env is not None else os.environ
    data = _read_toml(config_path or DEFAULT_CONFIG_FILE)
    data_norm = {str(key).strip().lower(): value for key, value in data.items()}

    def _env_or_data(env_key: str, data_keys: tuple[str, ...], default: Any) -> Any:
        env_val = env.get(env_key)
        if env_val is not None and str(env_val).strip():
            return env_val
        for key in data_keys:
            value = data_norm.get(str(key).strip().lower())
            if value is None:
                continue
            if isinstance(value, str) and not value.strip():
                continue
            return value
        return default

    def _env_text(env_key: str, data_keys: tuple[str, ...], default: str) -> str:
        raw = _env_or_data(env_key, data_keys, default)
        text = str(raw or "").strip()
        return text or default

    api_key_raw = _env_or_data("FIVESIM_API_KEY", ("api_key", "fivesim_api_key"), None)
    api_key = str(api_key_raw).strip() if api_key_raw is not None else None
    if api_key == "":
        api_key = None

    default_country = _env_text("FIVESIM_COUNTRY", ("country", "fivesim_country"), "england")
    default_operator = _env_text("FIVESIM_OPERATOR", ("operator", "fivesim_operator"), "any")
    default_product = _env_text(
        "FIVESIM_SERVICE",
        ("service", "fivesim_service", "product", "default_product"),
        "telegram",
    )
    base_url = _env_text("FIVESIM_BASE_URL", ("base_url", "fivesim_base_url"), "https://5sim.net")

    request_timeout_raw = _env_or_data("FIVESIM_TIMEOUT", ("timeout", "fivesim_timeout"), 10.0)
    request_timeout = _to_float(request_timeout_raw, default=10.0)

    max_retries_raw = _env_or_data("FIVESIM_MAX_RETRIES", ("max_retries", "fivesim_max_retries"), 3)
    max_retries = _to_int(max_retries_raw, default=3)

    max_price_raw = _env_or_data(
        "FIVESIM_MAX_PRICE_PER_NUMBER",
        ("max_price_per_number", "fivesim_max_price_per_number"),
        2.5,
    )
    max_price_per_number = _to_float(max_price_raw, default=2.5)

    prefer_raw = _env_or_data(
        "FIVESIM_PREFER_CHEAPEST",
        ("prefer_cheapest", "fivesim_prefer_cheapest"),
        True,
    )
    prefer_cheapest = _to_bool(prefer_raw, default=True)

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
