from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class LicenseState:
    activated: bool = False
    product_key: str = ""
    activated_at: str = ""
    license_mode: str = "dummy"
    machine_fingerprint: str = ""
    app_version: str = ""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
