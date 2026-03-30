from dataclasses import dataclass


@dataclass
class Proxy:
    host: str
    port: int
    user: str | None = None
    password: str | None = None
    tag: str | None = None
