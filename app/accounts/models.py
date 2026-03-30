from dataclasses import dataclass


@dataclass
class Account:
    username: str
    status: str = "idle"
    assigned_device: str | None = None
