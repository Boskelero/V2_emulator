from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Iterable

from app.features.emulator.models import DeviceInstance


class DeviceBackend(ABC):
    """Port that every device backend must implement."""

    @abstractmethod
    def list_instances(self) -> Iterable[DeviceInstance]:
        ...

    @abstractmethod
    def start(self, name: str) -> bool:
        ...

    @abstractmethod
    def stop(self, name: str) -> bool:
        ...
