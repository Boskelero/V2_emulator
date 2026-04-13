from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, List


@dataclass(frozen=True)
class FiveSimNumber:
    phone_number: str
    order_id: Optional[str] = None
    country: Optional[str] = None
    product: Optional[str] = None
    operator: Optional[str] = None
    price: Optional[float] = None
    status: str = "NUMBER_RESERVED"


@dataclass(frozen=True)
class FiveSimSMS:
    text: str
    code: Optional[str]
    sender: Optional[str]
    created_at: Optional[str]


@dataclass(frozen=True)
class FiveSimOrder:
    order_id: str
    phone_number: str
    country: Optional[str]
    operator: Optional[str]
    product: Optional[str]
    price: Optional[float]
    status: str
    sms: List[FiveSimSMS]
    created_at: Optional[str]
    expires_at: Optional[str]


@dataclass(frozen=True)
class FiveSimPriceCandidate:
    country: str
    operator: str
    product: str
    price: float
    count: int
    rate: Optional[float] = None
