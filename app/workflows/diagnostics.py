from __future__ import annotations

from typing import List


class Diagnostics:
    """Simple environment and backend checks."""

    def __init__(self, device_manager, logger):
        self.device_manager = device_manager
        self.logger = logger

    def run(self) -> str:
        lines: List[str] = []
        backends = self.device_manager.list_backends()
        lines.append(f"Backends: {', '.join(backends) if backends else 'none'}")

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
