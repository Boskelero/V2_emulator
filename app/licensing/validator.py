from __future__ import annotations

from dataclasses import dataclass


VALID_TEST_KEYS = {
    "DEMO-KEY-123",
    "BETA-ACCESS-001",
    "TEST-ACTIVATE-999",
}


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    message: str


class DummyProductKeyValidator:
    """Local dummy validator for v1 flow testing."""

    def validate(self, product_key: str, machine_fingerprint: str) -> ValidationResult:
        normalized = str(product_key or "").strip().upper()
        if not normalized:
            return ValidationResult(ok=False, message="Product key is required.")
        if normalized in VALID_TEST_KEYS:
            return ValidationResult(ok=True, message="Activation successful.")
        return ValidationResult(ok=False, message="Invalid product key.")
