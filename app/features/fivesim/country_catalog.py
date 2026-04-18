from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .config import FiveSimConfig, load_fivesim_config
from .service import FiveSimService

PROJECT_ROOT = Path(__file__).resolve().parents[3]
COUNTRY_CACHE_FILE = (PROJECT_ROOT / "data" / "fivesim_countries.json").resolve()

# Compatibility fallback only. Primary source should be 5sim country metadata.
FALLBACK_PROXY_CODE_BY_COUNTRY = {
    "england": "UK",
    "united kingdom": "UK",
    "uk": "UK",
    "austria": "AT",
    "bulgaria": "BG",
    "usa": "US",
    "united states": "US",
    "us": "US",
    "canada": "CA",
    "france": "FR",
    "germany": "DE",
    "italy": "IT",
    "spain": "ES",
    "netherlands": "NL",
    "hungary": "HU",
    "india": "IN",
    "russia": "RU",
    "ukraine": "UA",
}


@dataclass(frozen=True)
class FiveSimCountryMeta:
    key: str
    title: str
    iso_code: str
    proxy_code: str
    phone_prefix: str


def list_country_metadata(
    *,
    allow_remote: bool,
    force_refresh: bool = False,
    config: FiveSimConfig | None = None,
) -> tuple[list[FiveSimCountryMeta], str]:
    if not force_refresh:
        cached = _read_cached_metadata()
        if cached:
            return cached, ""

    if allow_remote:
        try:
            fetched = _fetch_remote_metadata(config=config)
            if fetched:
                _write_cached_metadata(fetched)
                return fetched, ""
            return _read_cached_metadata(), "5sim country list returned no usable entries."
        except Exception as exc:
            cached = _read_cached_metadata()
            if cached:
                return cached, f"5sim country list refresh failed: {_short_error(exc)}"
            return [], f"5sim country list load failed: {_short_error(exc)}"

    return _read_cached_metadata(), ""


def resolve_proxy_code_for_country(country: str | None, *, allow_remote: bool = False) -> str:
    normalized = _normalize_country_key(country)
    if not normalized:
        return ""

    entries, _ = list_country_metadata(allow_remote=allow_remote, force_refresh=False)
    for entry in entries:
        if normalized == _normalize_country_key(entry.key):
            return str(entry.proxy_code or "")
        if normalized == _normalize_country_key(entry.title):
            return str(entry.proxy_code or "")

    fallback = FALLBACK_PROXY_CODE_BY_COUNTRY.get(normalized)
    if fallback:
        return fallback
    if len(normalized) == 2 and normalized.isalpha():
        return _normalize_proxy_code(normalized)
    return ""


def resolve_country_title(country: str | None, *, allow_remote: bool = False) -> str:
    normalized = _normalize_country_key(country)
    if not normalized:
        return ""

    entries, _ = list_country_metadata(allow_remote=allow_remote, force_refresh=False)
    for entry in entries:
        if normalized == _normalize_country_key(entry.key):
            return str(entry.title or "")
        if normalized == _normalize_country_key(entry.title):
            return str(entry.title or "")
    return str(country or "")


def _fetch_remote_metadata(*, config: FiveSimConfig | None = None) -> list[FiveSimCountryMeta]:
    base = config or load_fivesim_config()
    # Country list fetch is UI metadata. Keep it lightweight to avoid long UI stalls.
    lightweight = FiveSimConfig(
        api_key=base.api_key,
        default_country=base.default_country,
        default_operator=base.default_operator,
        default_product=base.default_product,
        base_url=base.base_url,
        request_timeout=min(float(base.request_timeout or 10.0), 5.0),
        max_retries=1,
        max_price_per_number=base.max_price_per_number,
        prefer_cheapest=base.prefer_cheapest,
    )
    service = FiveSimService(lightweight)
    payload = service.get_countries()
    return _parse_country_payload(payload)


def _parse_country_payload(payload: Any) -> list[FiveSimCountryMeta]:
    rows = _iter_country_rows(payload)
    seen: dict[str, FiveSimCountryMeta] = {}
    for dict_key, row in rows:
        item = _parse_country_row(dict_key=dict_key, row=row)
        if item is None:
            continue
        if item.key in seen:
            continue
        seen[item.key] = item
    return sorted(seen.values(), key=lambda item: (item.title.lower(), item.key))


def _iter_country_rows(payload: Any) -> list[tuple[str | None, Any]]:
    if isinstance(payload, list):
        return [(None, row) for row in payload]
    if isinstance(payload, dict):
        for nested_key in ("countries", "data", "items", "list", "result"):
            nested = payload.get(nested_key)
            if isinstance(nested, list):
                return [(None, row) for row in nested]
            if isinstance(nested, dict):
                return [(str(key), row) for key, row in nested.items()]
        return [(str(key), row) for key, row in payload.items()]
    return []


def _parse_country_row(*, dict_key: str | None, row: Any) -> FiveSimCountryMeta | None:
    key_raw = dict_key
    title_raw = dict_key
    iso_raw = ""
    prefix_raw = ""

    if isinstance(row, dict):
        key_raw = _first_text(
            row,
            ("key", "slug", "id", "country", "name", "country_name"),
            default=dict_key,
        )
        title_raw = _first_text(
            row,
            ("title", "name", "country_name", "english", "label"),
            default=key_raw or dict_key,
        )
        iso_raw = _first_text(
            row,
            ("iso", "iso2", "code", "country_code", "short"),
            default="",
        )
        prefix_raw = _first_text(
            row,
            ("prefix", "phone_prefix", "dial_code", "phone_code"),
            default="",
        )
        if not prefix_raw:
            prefix_raw = _extract_prefix_from_row(row)
    elif isinstance(row, str):
        key_raw = row
        title_raw = row
    elif row is None:
        key_raw = dict_key
        title_raw = dict_key
    else:
        key_raw = str(row)
        title_raw = str(row)

    key = _normalize_country_key(key_raw)
    if not key:
        return None

    title = str(title_raw or "").strip()
    if not title:
        title = key.replace("_", " ").replace("-", " ").strip().title()

    iso_code = _normalize_iso_code(iso_raw)
    proxy_code = _normalize_proxy_code(iso_code)
    if not proxy_code:
        proxy_code = _normalize_proxy_code(key)
    if not proxy_code:
        fallback = FALLBACK_PROXY_CODE_BY_COUNTRY.get(key)
        if fallback:
            proxy_code = fallback

    phone_prefix = _normalize_phone_prefix(prefix_raw)
    return FiveSimCountryMeta(
        key=key,
        title=title,
        iso_code=iso_code,
        proxy_code=proxy_code,
        phone_prefix=phone_prefix,
    )


def _normalize_country_key(value: Any) -> str:
    return str(value or "").strip().lower()


def _normalize_iso_code(value: Any) -> str:
    raw = str(value or "").strip().upper()
    if len(raw) == 2 and raw.isalpha():
        return raw
    return ""


def _normalize_proxy_code(value: Any) -> str:
    code = str(value or "").strip().upper()
    if not code:
        return ""
    if code == "GB":
        return "UK"
    if len(code) == 2 and code.isalpha():
        return code
    return ""


def _normalize_phone_prefix(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if text.startswith("{") or text.startswith("["):
        plus_match = re.search(r"\+\d{1,6}", text)
        if plus_match:
            return plus_match.group(0)
        digit_match = re.search(r"\b\d{1,6}\b", text)
        if digit_match:
            return f"+{digit_match.group(0)}"
        return ""
    if text.startswith("+"):
        return text
    if text.isdigit():
        return f"+{text}"
    return text


def _first_text(data: dict[str, Any], keys: tuple[str, ...], *, default: str | None) -> str:
    for key in keys:
        value = data.get(key)
        if value is None:
            continue
        if isinstance(value, (dict, list, tuple, set)):
            continue
        text = str(value).strip()
        if text:
            return text
    return str(default or "")


def _extract_prefix_from_row(data: dict[str, Any]) -> str:
    for key in ("prefix", "phone_prefix", "dial_code", "phone_code"):
        extracted = _extract_prefix_value(data.get(key))
        if extracted:
            return extracted
    return ""


def _extract_prefix_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(int(value)).strip()
    if isinstance(value, dict):
        for key in value.keys():
            token = _extract_prefix_value(key)
            if token:
                return token
        for nested in value.values():
            token = _extract_prefix_value(nested)
            if token:
                return token
        return ""
    if isinstance(value, (list, tuple, set)):
        for item in value:
            token = _extract_prefix_value(item)
            if token:
                return token
        return ""
    return ""


def _read_cached_metadata() -> list[FiveSimCountryMeta]:
    if not COUNTRY_CACHE_FILE.exists():
        return []
    try:
        payload = json.loads(COUNTRY_CACHE_FILE.read_text(encoding="utf-8") or "[]")
    except Exception:
        return []
    if not isinstance(payload, list):
        return []
    out: list[FiveSimCountryMeta] = []
    for row in payload:
        if not isinstance(row, dict):
            continue
        key = _normalize_country_key(row.get("key"))
        if not key:
            continue
        title = str(row.get("title") or key).strip()
        iso_code = _normalize_iso_code(row.get("iso_code"))
        proxy_code = _normalize_proxy_code(row.get("proxy_code"))
        phone_prefix = _normalize_phone_prefix(row.get("phone_prefix"))
        out.append(
            FiveSimCountryMeta(
                key=key,
                title=title,
                iso_code=iso_code,
                proxy_code=proxy_code,
                phone_prefix=phone_prefix,
            )
        )
    return sorted(out, key=lambda item: (item.title.lower(), item.key))


def _write_cached_metadata(entries: list[FiveSimCountryMeta]) -> None:
    COUNTRY_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = [asdict(item) for item in entries]
    COUNTRY_CACHE_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _short_error(exc: Exception) -> str:
    text = str(exc or "").strip()
    if "\n" in text:
        text = text.splitlines()[0]
    return text[:200] if text else "unknown error"
