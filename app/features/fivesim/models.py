from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class FiveSimNumber:
    phone_number: str
    order_id: Optional[str] = None
    country: Optional[str] = None
    service: Optional[str] = None
    status: str = "NUMBER_RESERVED"

