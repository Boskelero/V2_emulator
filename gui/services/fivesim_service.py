from __future__ import annotations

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
from app.features.fivesim.service import FiveSimService
from gui.services.common import project_path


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


class FiveSimDataService:
    _KEY_ORDER = ["api_key", "country", "max_price_per_number", "prefer_cheapest"]

    def __init__(self, config_path: Path | None = None):
        self.config_path = self._resolve_to_absolute(config_path or DEFAULT_CONFIG_FILE)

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
