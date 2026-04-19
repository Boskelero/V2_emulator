from __future__ import annotations

import hashlib
import os
import platform
import socket
from dataclasses import dataclass

from app.licensing.models import LicenseState, utc_now_iso
from app.licensing.storage import LicenseStateStorage
from app.licensing.validator import DummyProductKeyValidator, ValidationResult


@dataclass(frozen=True)
class ActivationResult:
    ok: bool
    message: str
    state: LicenseState


class ActivationService:
    def __init__(
        self,
        *,
        storage: LicenseStateStorage | None = None,
        validator: DummyProductKeyValidator | None = None,
        app_version: str | None = None,
    ):
        self.storage = storage or LicenseStateStorage()
        self.validator = validator or DummyProductKeyValidator()
        self.app_version = str(app_version or os.getenv("APP_VERSION") or "local-dev")

    def machine_fingerprint(self) -> str:
        payload = "|".join(
            [
                socket.gethostname(),
                platform.system(),
                platform.release(),
                platform.machine(),
            ]
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]

    def get_state(self) -> LicenseState:
        return self.storage.load()

    def is_activated(self) -> bool:
        state = self.get_state()
        if not state.activated:
            return False
        expected_fp = self.machine_fingerprint()
        if not state.machine_fingerprint:
            return False
        return state.machine_fingerprint == expected_fp

    def activate(self, product_key: str) -> ActivationResult:
        fp = self.machine_fingerprint()
        validation: ValidationResult = self.validator.validate(product_key=product_key, machine_fingerprint=fp)
        if not validation.ok:
            return ActivationResult(ok=False, message=validation.message, state=self.get_state())

        normalized_key = str(product_key or "").strip().upper()
        state = LicenseState(
            activated=True,
            product_key=normalized_key,
            activated_at=utc_now_iso(),
            license_mode="dummy",
            machine_fingerprint=fp,
            app_version=self.app_version,
        )
        self.storage.save(state)
        return ActivationResult(ok=True, message=validation.message, state=state)

    def reset_activation(self) -> None:
        self.storage.reset()
