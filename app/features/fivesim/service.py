from __future__ import annotations

from typing import Optional

from .config import FiveSimConfig, load_fivesim_config
from .models import FiveSimNumber


class FiveSimService:
    """Stub 5sim service scaffold for future real API integration."""

    def __init__(self, config: FiveSimConfig | None = None):
        self.config = config or load_fivesim_config()

    # Stub implementations -------------------------------------------------
    def get_balance(self) -> Optional[float]:
        return None

    def get_number(self, country: Optional[str] = None, service: Optional[str] = None) -> FiveSimNumber:
        number = "+5573991970186"
        return FiveSimNumber(
            phone_number=number,
            order_id="dummy-order-001",
            country=country or self.config.default_country,
            service=service or self.config.default_service,
            status="NUMBER_RESERVED",
        )

    def get_code(self, order_id: str):
        return None

    def cancel_order(self, order_id: str) -> bool:
        return True

    def finish_order(self, order_id: str) -> bool:
        return True

