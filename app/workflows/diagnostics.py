from __future__ import annotations

from typing import List

from app.adb.client import ADBClient

class Diagnostics:
    """Simple environment and backend checks."""

    def __init__(self, device_manager, logger):
        self.device_manager = device_manager
        self.logger = logger

    def run(self) -> str:
        lines: List[str] = []
        backends = self.device_manager.list_backends()
        lines.append(f"Backends: {', '.join(backends) if backends else 'none'}")

        adb_lines = self._adb_summary(backends)
        lines.extend(adb_lines)

        # LDPlayer specific check (if present)
        if "ldplayer" in backends:
            backend = self.device_manager.backends.get("ldplayer")  # type: ignore[attr-defined]
            if backend:
                try:
                    console_path = getattr(backend, "console", "(unknown)")
                    lines.append(f"LDPlayer console: {console_path}")
                    instances = backend.list_instances()
                    lines.append(f"LDPlayer instances: {len(instances)}")
                    for inst in instances:
                        lines.append(f"- {inst.name} ({inst.state})")
                except Exception as exc:  # pragma: no cover
                    self.logger.exception("LDPlayer diagnostic failed: %s", exc)
                    lines.append(f"LDPlayer diagnostic failed: {exc}")

        # Generic backend summary
        for backend_name in backends:
            instances = self.device_manager.list_instances(backend_name)
            lines.append(f"{backend_name}: {len(instances)} instance(s) visible")

        return "\n".join(lines)

    # Internal helpers -------------------------------------------------
    def _adb_summary(self, backends: list[str]) -> List[str]:
        lines: List[str] = []

        adb_client = self._find_adb_client(backends)
        if not adb_client:
            lines.append("ADB: not initialized (no backend exposing adb client).")
            lines.append("Hint: set ADB_PATH to your adb.exe or add platform-tools to PATH.")
            return lines

        lines.append(f"ADB found at: {adb_client.adb_path}")
        try:
            version = adb_client.version()
            lines.append(f"ADB version: {version or '(empty response)'}")
        except Exception as exc:  # pragma: no cover - CLI diagnostic only
            self.logger.warning("ADB version check failed: %s", exc)
            lines.append(f"ADB version: error -> {exc}")

        try:
            devices = adb_client.devices()
            if devices:
                lines.append(f"Connected devices: {', '.join(devices)}")
            else:
                lines.append("Connected devices: none detected (start emulator or connect device).")
        except Exception as exc:  # pragma: no cover - CLI diagnostic only
            self.logger.warning("ADB devices check failed: %s", exc)
            lines.append(f"Connected devices: error -> {exc}")

        return lines

    def _find_adb_client(self, backends: list[str]) -> ADBClient | None:
        # Prefer ldplayer backend if available; fall back to any backend exposing .adb
        if "ldplayer" in backends:
            backend = self.device_manager.backends.get("ldplayer")  # type: ignore[attr-defined]
            if backend and hasattr(backend, "adb"):
                return getattr(backend, "adb", None)
        for name in backends:
            backend = self.device_manager.backends.get(name)  # type: ignore[attr-defined]
            if backend and hasattr(backend, "adb"):
                return getattr(backend, "adb", None)
        return None
