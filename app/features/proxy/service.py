from app.features.proxy.pool import ProxyPool


class ProxyManager:
    """Coordinates proxy pool operations."""

    def __init__(self, pool: ProxyPool, logger):
        self.pool = pool
        self.logger = logger

    def import_list(self, proxies: list) -> int:
        """Import proxies from a parsed list."""
        added = self.pool.import_list(proxies)
        self.logger.info("Imported %d proxies", added)
        return added

    def acquire(self):
        proxy = self.pool.acquire()
        self.logger.debug("Acquire proxy -> %s", proxy)
        return proxy

    def release(self, proxy) -> None:
        self.pool.release(proxy)
        self.logger.debug("Released proxy -> %s", proxy)

    def count(self) -> int:
        return self.pool.count()
