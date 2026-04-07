from pathlib import Path

from app.features.proxy.pool import ProxyPool


class ProxyManager:
    """Coordinates proxy pool operations."""

    def __init__(self, pool: ProxyPool, logger, proxy_list_path: Path | None = None):
        self.pool = pool
        self.logger = logger
        self.proxy_list_path = proxy_list_path or Path("app/features/proxy/proxy-list.txt")
        self.proxy_list_path.parent.mkdir(parents=True, exist_ok=True)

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

    # File-based helpers --------------------------------------------------
    def file_count(self) -> int:
        if not self.proxy_list_path.exists():
            return 0
        return sum(1 for line in self.proxy_list_path.read_text(encoding="utf-8").splitlines() if line.strip())

    def file_first_lines(self, n: int = 5) -> list[str]:
        if not self.proxy_list_path.exists():
            return []
        lines = [line.strip() for line in self.proxy_list_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        return lines[:n]

    def file_add_proxies(self, lines: list[str]) -> int:
        lines = [ln.strip() for ln in lines if ln.strip()]
        if not lines:
            return 0

        existing = set()
        if self.proxy_list_path.exists():
            existing = {ln.strip() for ln in self.proxy_list_path.read_text(encoding="utf-8").splitlines() if ln.strip()}

        new_lines = [ln for ln in lines if ln not in existing]
        if not new_lines:
            return 0

        with self.proxy_list_path.open("a", encoding="utf-8") as fh:
            for ln in new_lines:
                fh.write(ln + "\n")
        self.logger.info("Added %d new proxies to file", len(new_lines))
        return len(new_lines)
