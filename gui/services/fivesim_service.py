from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
import re
from typing import Any

from app.features.fivesim.config import (
    DEFAULT_CONFIG_FILE,
    FiveSimConfig,
    load_fivesim_config,
)
from app.features.fivesim.country_catalog import (
    FiveSimCountryMeta,
    list_country_metadata,
    resolve_country_title,
    resolve_proxy_code_for_country,
)
from app.features.fivesim.service import FiveSimService
from gui.services.common import project_path
from gui.services.proxies_service import ProxiesDataService


@dataclass(frozen=True)
class FiveSimFormState:
    api_key: str
    country: str
    max_price_per_number: float
    prefer_cheapest: bool


@dataclass(frozen=True)
class FiveSimSaveResult:
    ok: bool
    errors: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class FiveSimActionResult:
    ok: bool
    message: str
    balance: float | None = None
    checked_at: str = "-"


@dataclass(frozen=True)
class CountryMatchSummary:
    selected_country: str
    expected_proxy_code: str
    socks5_matches: int
    http_matches: int
    socks5_total_scanned: int
    http_total_scanned: int
    status: str
    tone: str


@dataclass(frozen=True)
class CountryMarketSummary:
    country: str
    product: str
    available: bool
    cheapest_price: float | None
    highest_price: float | None
    operators_with_stock: int
    total_stock: int
    error_message: str = ""


@dataclass(frozen=True)
class FiveSimCountryOption:
    key: str
    title: str
    proxy_code: str
    iso_code: str
    phone_prefix: str
    display_label: str
    has_stock: bool = False
    operators_with_stock: int = 0
    total_stock: int = 0
    search_blob: str = ""


@dataclass(frozen=True)
class CountryProxyGuardReport:
    selected_country: str
    expected_proxy_code: str
    socks5_matches: int
    http_matches: int
    requires_http: bool
    blockers: list[str] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return len(self.blockers) == 0

    def to_run_block_message(self) -> str:
        lines = [
            "Run blocked:",
            f"Selected 5sim country = {self.selected_country or '-'}",
            f"Expected proxy code = {self.expected_proxy_code or '-'}",
            f"Matching SOCKS5 proxies = {self.socks5_matches}",
        ]
        if self.requires_http:
            lines.append(f"Matching HTTP proxies = {self.http_matches}")
        if self.blockers:
            lines.append("")
            lines.extend(self.blockers)
        return "\n".join(lines)


class FiveSimDataService:
    _KEY_ORDER = ["api_key", "country", "max_price_per_number", "prefer_cheapest"]

    def __init__(self, config_path: Path | None = None):
        self.config_path = self._resolve_to_absolute(config_path or DEFAULT_CONFIG_FILE)
        self.proxies_service = ProxiesDataService()
        self._country_base_cache: list[FiveSimCountryOption] = []
        self._country_options_notice: str = ""
        self._country_stock_loaded = False
        self._country_stock_filter_ready = False
        self._country_stock_notice: str = ""
        self._country_stock_cache: dict[str, tuple[int, int]] = {}

    def load_form_state(self) -> FiveSimFormState:
        cfg = load_fivesim_config(env={}, config_path=self.config_path)
        return FiveSimFormState(
            api_key=str(cfg.api_key or ""),
            country=str(cfg.default_country or "england"),
            max_price_per_number=float(cfg.max_price_per_number),
            prefer_cheapest=bool(cfg.prefer_cheapest),
        )

    def save_form_state(self, raw: dict[str, Any]) -> FiveSimSaveResult:
        state, errors = self.validate_form_state(raw)
        if errors or state is None:
            return FiveSimSaveResult(ok=False, errors=errors)

        try:
            self._write_toml_values(
                {
                    "api_key": state.api_key,
                    "country": state.country,
                    "max_price_per_number": state.max_price_per_number,
                    "prefer_cheapest": state.prefer_cheapest,
                }
            )
            return FiveSimSaveResult(ok=True)
        except Exception as exc:
            return FiveSimSaveResult(ok=False, errors=[str(exc)])

    def load_country_options(
        self,
        *,
        force_refresh: bool = False,
        show_all: bool = False,
        search_query: str = "",
        selected_country: str = "",
    ) -> tuple[list[FiveSimCountryOption], str]:
        self._ensure_country_base_cache(force_refresh=force_refresh)
        self._ensure_country_stock_cache(force_refresh=force_refresh)

        query = str(search_query or "").strip().lower()
        apply_search = bool(query)
        out: list[FiveSimCountryOption] = []

        for option in self._iter_country_options_with_stock():
            if (not show_all) and self._country_stock_filter_ready:
                if not option.has_stock:
                    continue
            if apply_search and (not self._option_matches_search(option, query)):
                continue
            out.append(option)

        out = self._dedupe_options(out)
        out.sort(key=lambda item: (item.title.lower(), item.key))

        notices: list[str] = []
        if self._country_options_notice:
            notices.append(self._country_options_notice)
        if self._country_stock_notice:
            notices.append(self._country_stock_notice)
        return out, " ".join(notices).strip()

    def test_connection(self, raw: dict[str, Any]) -> FiveSimActionResult:
        state, errors = self.validate_form_state(raw)
        if errors or state is None:
            return FiveSimActionResult(ok=False, message="; ".join(errors))
        if not state.api_key:
            return FiveSimActionResult(ok=False, message="API key is empty. Provider is not configured.")
        return self._probe_balance(state=state, connection_only=True)

    def check_balance(self, raw: dict[str, Any]) -> FiveSimActionResult:
        state, errors = self.validate_form_state(raw)
        if errors or state is None:
            return FiveSimActionResult(ok=False, message="; ".join(errors))
        if not state.api_key:
            return FiveSimActionResult(ok=False, message="API key is empty. Provider is not configured.")
        return self._probe_balance(state=state, connection_only=False)

    def status_for(self, raw: dict[str, Any]) -> tuple[str, str]:
        state, errors = self.validate_form_state(raw)
        if errors or state is None:
            return "Error", "danger"
        if not state.api_key:
            return "Not configured", "warning"
        return "Ready", "success"

    def country_match_summary(self, raw: dict[str, Any]) -> CountryMatchSummary:
        selected_country = str(raw.get("country", "")).strip()
        expected_proxy_code = resolve_proxy_code_for_country(selected_country, allow_remote=False)
        selected_country_display = resolve_country_title(selected_country, allow_remote=False) or selected_country

        entries = self.proxies_service.load_entries()
        socks5_total = 0
        http_total = 0
        socks5_matches = 0
        http_matches = 0

        for row in entries:
            if str(row.get("status") or "").lower() != "valid":
                continue
            pool = str(row.get("pool") or "").upper()
            code = str(row.get("detected_country_code") or "").upper()
            if pool == "SOCKS5":
                socks5_total += 1
                if expected_proxy_code and code == expected_proxy_code:
                    socks5_matches += 1
            elif pool == "HTTP":
                http_total += 1
                if expected_proxy_code and code == expected_proxy_code:
                    http_matches += 1

        if not expected_proxy_code:
            status = "Unknown country mapping"
            tone = "warning"
        elif socks5_matches > 0 and http_matches > 0:
            status = "Good match"
            tone = "success"
        elif socks5_matches == 0 and http_matches == 0:
            status = "Warning: no matching proxies"
            tone = "warning"
        elif socks5_matches == 0:
            status = "Warning: no matching SOCKS5 proxies"
            tone = "warning"
        else:
            status = "Warning: no matching HTTP proxies"
            tone = "warning"

        return CountryMatchSummary(
            selected_country=selected_country_display or "-",
            expected_proxy_code=expected_proxy_code or "-",
            socks5_matches=socks5_matches,
            http_matches=http_matches,
            socks5_total_scanned=socks5_total,
            http_total_scanned=http_total,
            status=status,
            tone=tone,
        )

    def get_country_market_summary(self, country: str) -> CountryMarketSummary:
        selected_country = str(country or "").strip()
        if not selected_country:
            return CountryMarketSummary(
                country="-",
                product="telegram",
                available=False,
                cheapest_price=None,
                highest_price=None,
                operators_with_stock=0,
                total_stock=0,
                error_message="Country is required for market check.",
            )

        cfg = load_fivesim_config(env={}, config_path=self.config_path)
        service = FiveSimService(cfg)

        try:
            candidates = service.get_price_candidates(product="telegram", country=selected_country)
        except Exception as exc:
            return CountryMarketSummary(
                country=selected_country,
                product="telegram",
                available=False,
                cheapest_price=None,
                highest_price=None,
                operators_with_stock=0,
                total_stock=0,
                error_message=f"Market check failed: {self._short_error_text(exc)}",
            )

        in_stock = [item for item in candidates if int(item.count or 0) > 0]
        if not in_stock:
            return CountryMarketSummary(
                country=selected_country,
                product="telegram",
                available=False,
                cheapest_price=None,
                highest_price=None,
                operators_with_stock=0,
                total_stock=0,
            )

        operators = {
            str(item.operator or "").strip().lower()
            for item in in_stock
            if str(item.operator or "").strip()
        }
        prices = [float(item.price) for item in in_stock]
        total_stock = sum(max(int(item.count or 0), 0) for item in in_stock)

        return CountryMarketSummary(
            country=selected_country,
            product="telegram",
            available=True,
            cheapest_price=min(prices) if prices else None,
            highest_price=max(prices) if prices else None,
            operators_with_stock=len(operators),
            total_stock=total_stock,
        )

    def country_proxy_guard_report_from_config(self, *, require_http: bool = True) -> CountryProxyGuardReport:
        cfg = load_fivesim_config(env={}, config_path=self.config_path)
        selected_country = str(cfg.default_country or "").strip()
        summary = self.country_match_summary({"country": selected_country})

        expected_code = str(summary.expected_proxy_code or "").strip()
        if expected_code == "-":
            expected_code = ""

        blockers: list[str] = []
        country_label = selected_country or "-"
        if not expected_code:
            blockers.append(f"Selected 5sim country is not mapped to a proxy code: {country_label}.")
        else:
            if int(summary.socks5_matches) <= 0:
                blockers.append(
                    f"No matching SOCKS5 proxies found for selected 5sim country: {country_label} ({expected_code})."
                )
            if require_http and int(summary.http_matches) <= 0:
                blockers.append(
                    f"No matching HTTP proxies found for selected 5sim country: {country_label} ({expected_code})."
                )

        return CountryProxyGuardReport(
            selected_country=country_label,
            expected_proxy_code=expected_code or "-",
            socks5_matches=int(summary.socks5_matches),
            http_matches=int(summary.http_matches),
            requires_http=bool(require_http),
            blockers=blockers,
        )

    def validate_form_state(self, raw: dict[str, Any]) -> tuple[FiveSimFormState | None, list[str]]:
        errors: list[str] = []

        api_key = str(raw.get("api_key", "")).strip()
        country = str(raw.get("country", "")).strip()
        max_price_raw = str(raw.get("max_price_per_number", "")).strip()
        prefer_raw = raw.get("prefer_cheapest", False)

        if not country:
            errors.append("Country is required.")

        max_price = self._parse_positive_float(max_price_raw, "Max price per number", errors)
        prefer_cheapest = self._parse_bool(prefer_raw, "Prefer cheapest", errors)

        if errors:
            return None, errors

        return (
            FiveSimFormState(
                api_key=api_key,
                country=country,
                max_price_per_number=max_price,
                prefer_cheapest=prefer_cheapest,
            ),
            [],
        )

    def _probe_balance(self, *, state: FiveSimFormState, connection_only: bool) -> FiveSimActionResult:
        cfg = self._to_core_config_with_overrides(state)
        if not cfg.api_key:
            return FiveSimActionResult(ok=False, message="API key is empty. Provider is not configured.")

        service = FiveSimService(cfg)
        try:
            balance = service.get_balance()
        except Exception as exc:
            checked_at = self._now_text()
            return FiveSimActionResult(
                ok=False,
                message=f"Connection failed: {exc}",
                checked_at=checked_at,
            )

        checked_at = self._now_text()
        if balance is None:
            return FiveSimActionResult(
                ok=False,
                message="Connected but could not read balance value.",
                checked_at=checked_at,
            )

        balance_value = float(balance)
        if connection_only:
            return FiveSimActionResult(
                ok=True,
                message="Connection successful.",
                balance=balance_value,
                checked_at=checked_at,
            )

        return FiveSimActionResult(
            ok=True,
            message="Balance fetched successfully.",
            balance=balance_value,
            checked_at=checked_at,
        )

    def _to_core_config_with_overrides(self, state: FiveSimFormState) -> FiveSimConfig:
        base = load_fivesim_config(env={}, config_path=self.config_path)
        return FiveSimConfig(
            api_key=state.api_key or None,
            default_country=state.country,
            default_operator=base.default_operator,
            default_product=base.default_product,
            base_url=base.base_url,
            request_timeout=base.request_timeout,
            max_retries=base.max_retries,
            max_price_per_number=state.max_price_per_number,
            prefer_cheapest=state.prefer_cheapest,
        )

    def _resolve_to_absolute(self, raw: Path | str) -> Path:
        path = Path(raw)
        if path.is_absolute():
            return path
        return project_path(str(path))

    def _write_toml_values(self, values: dict[str, Any]) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        existing_lines = []
        if self.config_path.exists():
            existing_lines = self.config_path.read_text(encoding="utf-8").splitlines()

        key_pattern = re.compile(r"^\s*([A-Za-z0-9_]+)\s*=")
        seen: set[str] = set()
        out_lines: list[str] = []

        for line in existing_lines:
            match = key_pattern.match(line)
            if not match:
                out_lines.append(line)
                continue
            key = match.group(1)
            if key not in values:
                out_lines.append(line)
                continue
            comment = self._extract_inline_comment(line)
            rendered = f"{key} = {self._format_toml_value(values[key])}"
            if comment:
                rendered = f"{rendered} {comment}"
            out_lines.append(rendered)
            seen.add(key)

        if out_lines and out_lines[-1].strip():
            out_lines.append("")

        for key in self._KEY_ORDER:
            if key not in values:
                continue
            if key in seen:
                continue
            value = values.get(key)
            out_lines.append(f"{key} = {self._format_toml_value(value)}")

        text = "\n".join(out_lines).rstrip() + "\n"
        self.config_path.write_text(text, encoding="utf-8")

    def _format_toml_value(self, value: Any) -> str:
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, int):
            return str(value)
        if isinstance(value, float):
            if value.is_integer():
                return str(int(value))
            return f"{value:.6f}".rstrip("0").rstrip(".")
        text = str(value or "")
        escaped = text.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'

    def _extract_inline_comment(self, line: str) -> str:
        in_quotes = False
        escaped = False
        for idx, char in enumerate(line):
            if escaped:
                escaped = False
                continue
            if char == "\\" and in_quotes:
                escaped = True
                continue
            if char == '"':
                in_quotes = not in_quotes
                continue
            if char == "#" and not in_quotes:
                return line[idx:].strip()
        return ""

    def _parse_positive_float(self, raw: str, label: str, errors: list[str]) -> float:
        try:
            value = float(raw)
        except Exception:
            errors.append(f"{label} must be a number.")
            return 0.0
        if value <= 0:
            errors.append(f"{label} must be greater than 0.")
        return value

    def _parse_bool(self, value: Any, label: str, errors: list[str]) -> bool:
        if isinstance(value, bool):
            return value
        token = str(value).strip().lower()
        if token in {"1", "true", "yes", "on"}:
            return True
        if token in {"0", "false", "no", "off"}:
            return False
        errors.append(f"{label} must be true/false.")
        return False

    def _now_text(self) -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    @property
    def config_path_text(self) -> str:
        return str(self.config_path)

    def _short_error_text(self, exc: Exception) -> str:
        text = str(exc or "").strip()
        if "\n" in text:
            text = text.splitlines()[0]
        if not text:
            return "unknown error"
        return text[:200]

    def _ensure_country_base_cache(self, *, force_refresh: bool) -> None:
        if self._country_base_cache and not force_refresh:
            return

        cfg = load_fivesim_config(env={}, config_path=self.config_path)
        metadata, notice = list_country_metadata(
            allow_remote=True,
            force_refresh=force_refresh,
            config=cfg,
        )
        options = self._to_country_options(metadata)
        if not options:
            saved_country = str(cfg.default_country or "").strip()
            if saved_country:
                saved_code = resolve_proxy_code_for_country(saved_country, allow_remote=False)
                saved_title = self._clean_country_title(
                    resolve_country_title(saved_country, allow_remote=False) or saved_country
                )
                options = [
                    FiveSimCountryOption(
                        key=saved_country,
                        title=saved_title,
                        proxy_code=saved_code,
                        iso_code=saved_code,
                        phone_prefix="",
                        display_label=self._country_display_label(saved_title, saved_code, ""),
                        search_blob=self._country_search_blob(
                            key=saved_country,
                            title=saved_title,
                            proxy_code=saved_code,
                            iso_code=saved_code,
                            phone_prefix="",
                        ),
                    )
                ]
        self._country_base_cache = list(options)
        self._country_options_notice = str(notice or "")
        if force_refresh:
            self._country_stock_loaded = False
            self._country_stock_filter_ready = False
            self._country_stock_notice = ""
            self._country_stock_cache = {}

    def _ensure_country_stock_cache(self, *, force_refresh: bool) -> None:
        if self._country_stock_loaded and not force_refresh:
            return

        cfg = load_fivesim_config(env={}, config_path=self.config_path)
        lightweight = FiveSimConfig(
            api_key=cfg.api_key,
            default_country=cfg.default_country,
            default_operator=cfg.default_operator,
            default_product=cfg.default_product,
            base_url=cfg.base_url,
            request_timeout=min(float(cfg.request_timeout or 10.0), 5.0),
            max_retries=1,
            max_price_per_number=cfg.max_price_per_number,
            prefer_cheapest=cfg.prefer_cheapest,
        )
        service = FiveSimService(lightweight)
        operators_by_country: dict[str, set[str]] = defaultdict(set)
        total_by_country: dict[str, int] = defaultdict(int)

        try:
            candidates = service.get_price_candidates(product="telegram", country=None)
        except Exception as exc:
            self._country_stock_cache = {}
            self._country_stock_filter_ready = False
            self._country_stock_notice = f"Country stock filter unavailable: {self._short_error_text(exc)}"
            self._country_stock_loaded = True
            return

        for item in candidates:
            country_key = str(item.country or "").strip().lower()
            if not country_key:
                continue
            count = max(int(item.count or 0), 0)
            if count <= 0:
                continue
            total_by_country[country_key] += count
            operator_key = str(item.operator or "").strip().lower() or "_unknown"
            operators_by_country[country_key].add(operator_key)

        stock_cache: dict[str, tuple[int, int]] = {}
        for country_key, total_stock in total_by_country.items():
            operators_with_stock = len(operators_by_country.get(country_key) or set())
            stock_cache[country_key] = (operators_with_stock, int(total_stock))

        self._country_stock_cache = stock_cache
        self._country_stock_filter_ready = True
        self._country_stock_notice = ""
        self._country_stock_loaded = True

    def _iter_country_options_with_stock(self) -> list[FiveSimCountryOption]:
        out: list[FiveSimCountryOption] = []
        for base in self._country_base_cache:
            key = str(base.key or "").strip().lower()
            operators_with_stock = 0
            total_stock = 0
            if key in self._country_stock_cache:
                operators_with_stock, total_stock = self._country_stock_cache[key]
            has_stock = operators_with_stock > 0 and total_stock > 0
            out.append(
                FiveSimCountryOption(
                    key=base.key,
                    title=base.title,
                    proxy_code=base.proxy_code,
                    iso_code=base.iso_code,
                    phone_prefix=base.phone_prefix,
                    display_label=base.display_label,
                    has_stock=has_stock,
                    operators_with_stock=operators_with_stock,
                    total_stock=total_stock,
                    search_blob=base.search_blob,
                )
            )
        return out

    def _dedupe_options(self, options: list[FiveSimCountryOption]) -> list[FiveSimCountryOption]:
        seen: set[str] = set()
        out: list[FiveSimCountryOption] = []
        for item in options:
            key = str(item.key or "").strip().lower()
            if not key or key in seen:
                continue
            seen.add(key)
            out.append(item)
        return out

    def _to_country_options(self, metadata: list[FiveSimCountryMeta]) -> list[FiveSimCountryOption]:
        seen: set[str] = set()
        out: list[FiveSimCountryOption] = []
        for item in metadata:
            key = str(item.key or "").strip().lower()
            if not key or key in seen:
                continue
            seen.add(key)
            title = self._clean_country_title(str(item.title or key).strip() or key)
            proxy_code = str(item.proxy_code or "").strip().upper()
            iso_code = str(item.iso_code or "").strip().upper()
            phone_prefix = str(item.phone_prefix or "").strip()
            out.append(
                FiveSimCountryOption(
                    key=key,
                    title=title,
                    proxy_code=proxy_code,
                    iso_code=iso_code,
                    phone_prefix=phone_prefix,
                    display_label=self._country_display_label(title, proxy_code, phone_prefix),
                    has_stock=False,
                    operators_with_stock=0,
                    total_stock=0,
                    search_blob=self._country_search_blob(
                        key=key,
                        title=title,
                        proxy_code=proxy_code,
                        iso_code=iso_code,
                        phone_prefix=phone_prefix,
                    ),
                )
            )
        return sorted(out, key=lambda item: (item.title.lower(), item.key))

    def _country_display_label(self, title: str, proxy_code: str, phone_prefix: str) -> str:
        core = str(title or "").strip() or "-"
        normalized_prefix = str(phone_prefix or "").strip()
        if normalized_prefix:
            return f"{core} ({normalized_prefix})"
        normalized_code = str(proxy_code or "").strip().upper()
        if normalized_code:
            return f"{core} ({normalized_code})"
        return core

    def _clean_country_title(self, raw: str) -> str:
        text = str(raw or "").strip()
        if not text:
            return ""
        compact = text.replace("_", " ").replace("-", " ").strip()
        if compact.islower():
            return compact.title()
        return compact

    def _country_search_blob(
        self,
        *,
        key: str,
        title: str,
        proxy_code: str,
        iso_code: str,
        phone_prefix: str,
    ) -> str:
        tokens = [
            str(key or "").strip().lower(),
            str(title or "").strip().lower(),
            str(proxy_code or "").strip().lower(),
            str(iso_code or "").strip().lower(),
            str(phone_prefix or "").strip().lower(),
        ]
        return " ".join(token for token in tokens if token)

    def _option_matches_search(self, option: FiveSimCountryOption, query: str) -> bool:
        tokens = [token for token in str(option.search_blob or "").split() if token]
        if not tokens:
            return False
        if len(query) <= 2:
            return any(token.startswith(query) for token in tokens)
        return any(query in token for token in tokens)
