from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.licensing.models import LicenseState


DEFAULT_LICENSE_STATE_PATH = Path("config/license_state.json")


class LicenseStateStorage:
    def __init__(self, state_path: Path | None = None):
        self.state_path = (state_path or DEFAULT_LICENSE_STATE_PATH).resolve()

    def load(self) -> LicenseState:
        payload = self._read_json(self.state_path)
        if not isinstance(payload, dict):
            return LicenseState()
        try:
            return LicenseState(
                activated=bool(payload.get("activated", False)),
                product_key=str(payload.get("product_key") or ""),
                activated_at=str(payload.get("activated_at") or ""),
                license_mode=str(payload.get("license_mode") or "dummy"),
                machine_fingerprint=str(payload.get("machine_fingerprint") or ""),
                app_version=str(payload.get("app_version") or ""),
            )
        except Exception:
            return LicenseState()

    def save(self, state: LicenseState) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "activated": bool(state.activated),
            "product_key": str(state.product_key or ""),
            "activated_at": str(state.activated_at or ""),
            "license_mode": str(state.license_mode or "dummy"),
            "machine_fingerprint": str(state.machine_fingerprint or ""),
            "app_version": str(state.app_version or ""),
        }
        self.state_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def reset(self) -> None:
        try:
            self.state_path.unlink(missing_ok=True)
        except TypeError:
            if self.state_path.exists():
                self.state_path.unlink()
        except Exception:
            pass

    def _read_json(self, path: Path) -> dict[str, Any] | None:
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8") or "{}")
        except Exception:
            return None
