from dataclasses import dataclass


@dataclass
class DeviceInstance:
    name: str
    backend: str
    state: str = "unknown"
    adb_port: int | None = None
    vbox_port: int | None = None
