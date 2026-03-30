from __future__ import annotations

from typing import Dict, Iterable

from app.features.emulator.models import DeviceInstance
from app.features.emulator.base import DeviceBackend


class DeviceManager:
    """Coordinates device backends (LDPlayer, real phone, cloud, etc.)."""

    def __init__(self, backends: Dict[str, DeviceBackend], logger):
        self.backends = backends
        self.logger = logger

    def list_backends(self) -> list[str]:
        return list(self.backends.keys())

    def list_instances(self, backend_name: str) -> list[DeviceInstance]:
        backend = self.backends.get(backend_name)
        if not backend:
            self.logger.warning("Backend not found: %s", backend_name)
            return []
        return list(backend.list_instances())

    def start_instance(self, backend_name: str, name: str) -> bool:
        backend = self._require_backend(backend_name)
        return backend.start(name)

    def stop_instance(self, backend_name: str, name: str) -> bool:
        backend = self._require_backend(backend_name)
        return backend.stop(name)

    # Internal helpers -------------------------------------------------
    def _require_backend(self, backend_name: str) -> DeviceBackend:
        backend = self.backends.get(backend_name)
        if not backend:
            raise ValueError(f"Unknown backend '{backend_name}'")
        return backend
