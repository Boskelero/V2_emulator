from __future__ import annotations

from typing import Iterable, Optional

from app.features.proxy.models import Proxy


class ProxyPool:
    """In-memory proxy pool placeholder. Replace with DB/persistent storage later."""

    def __init__(self):
        self._proxies: list[Proxy] = []

    # Load / import -----------------------------------------------------
    def import_list(self, proxies: Iterable[Proxy]) -> int:
        added = 0
        for p in proxies:
            self._proxies.append(p)
            added += 1
        return added

    # Leasing -----------------------------------------------------------
    def acquire(self) -> Optional[Proxy]:
        """Pop one proxy for use. TODO: add status, health, rotation, locking."""
        return self._proxies.pop(0) if self._proxies else None

    def release(self, proxy: Proxy) -> None:
        """Return proxy to pool. TODO: add health check results before re-adding."""
        self._proxies.append(proxy)

    # Introspection -----------------------------------------------------
    def all(self) -> list[Proxy]:
        return list(self._proxies)

    def count(self) -> int:
        return len(self._proxies)
