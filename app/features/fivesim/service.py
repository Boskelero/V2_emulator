from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .config import FiveSimConfig, load_fivesim_config


@dataclass(frozen=True)
class FiveSimNumber:
    phone_number: str
    order_id: Optional[str] = None
    country: Optional[str] = None
    service: Optional[str] = None
    status: str = "stub"


class FiveSimService:
    """Stub/dummy 5sim service for CLI scaffolding."""

    def __init__(self, config: FiveSimConfig | None = None):
        self.config = config or load_fivesim_config()

    # Stub implementations -------------------------------------------------
    def get_balance(self) -> float | None:
        return None

    def get_number(self, country: Optional[str] = None, service: Optional[str] = None) -> FiveSimNumber:
        number = "+972502575344"
        return FiveSimNumber(
            phone_number=number,
            order_id="stub-order-id",
            country=country or self.config.default_country,
            service=service or self.config.default_service,
            status="stub",
        )

    def get_code(self, order_id: str):
        return None

    def cancel_order(self, order_id: str) -> bool:
        return True

    def finish_order(self, order_id: str) -> bool:
        return True

