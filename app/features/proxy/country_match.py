from __future__ import annotations

import re

from app.features.fivesim.country_catalog import resolve_proxy_code_for_country
from app.features.fivesim.config import load_fivesim_config

COUNTRY_CODE_PATTERN = re.compile(r"static-([A-Za-z]{2})-ip-", re.IGNORECASE)


def map_fivesim_country_to_proxy_code(country: str | None) -> str:
    return resolve_proxy_code_for_country(country, allow_remote=False)


def extract_proxy_country_code(raw_line: str | None) -> str:
    text = str(raw_line or "").strip()
    if not text:
        return ""
    match = COUNTRY_CODE_PATTERN.search(text)
    if not match:
        return ""
    return str(match.group(1) or "").upper()


def resolve_runtime_country_selection() -> tuple[str, str]:
    cfg = load_fivesim_config()
    selected_country = str(cfg.default_country or "").strip()
    expected_proxy_code = map_fivesim_country_to_proxy_code(selected_country)
    return selected_country, expected_proxy_code
