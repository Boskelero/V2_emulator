from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from app.core.config import ADBConfig


class ADBClient:
    """Thin wrapper around adb CLI with auto-path resolution."""

    def __init__(self, config: ADBConfig, logger):
        self.logger = logger
        self.adb_path = self._resolve_adb_path(Path(config.executable))
        self.default_device = config.default_device

    def is_available(self) -> bool:
        try:
            result = self._run(["version"])
            return result.returncode == 0
        except FileNotFoundError:
            return False

    def devices(self) -> list[str]:
        result = self._run(["devices"])
        lines = result.stdout.splitlines()[1:]
        return [line.split()[0] for line in lines if line.strip()]

    def shell(self, command: str, device: str | None = None) -> str:
        target = device or self.default_device
        args = ["-s", target, "shell", command] if target else ["shell", command]
        result = self._run(args)
        return result.stdout

    # Internal helpers -------------------------------------------------
    def _run(self, args: list[str]) -> subprocess.CompletedProcess:
        cmd = [str(self.adb_path)] + args
        self.logger.debug("ADB cmd: %s", " ".join(cmd))
        return subprocess.run(cmd, capture_output=True, text=True, check=False)

    def _resolve_adb_path(self, configured: Path) -> Path:
        """Resolve adb.exe using configured path, env vars, PATH, and common install paths."""
        candidates = []
        if configured and str(configured) not in {"", "adb"}:
            candidates.append(configured)

        env_paths = [
            os.getenv("ADB_PATH"),
            os.getenv("ANDROID_HOME"),
            os.getenv("ANDROID_SDK_ROOT"),
        ]
        for env_path in env_paths:
            if not env_path:
                continue
            p = Path(env_path)
            if p.name.lower() == "adb.exe":
                candidates.append(p)
            else:
                candidates.append(p / "platform-tools" / "adb.exe")

        # PATH lookup (returns absolute if found)
        path_adb = shutil.which("adb")
        if path_adb:
            candidates.append(Path(path_adb))

        # Common defaults
        candidates.extend(
            [
                Path(r"C:\Android\platform-tools\adb.exe"),
                Path(r"C:\Program Files\Android\platform-tools\adb.exe"),
                Path(r"C:\Program Files (x86)\Android\platform-tools\adb.exe"),
                Path(os.path.expanduser(r"~\AppData\Local\Android\Sdk\platform-tools\adb.exe")),
            ]
        )

        for path in candidates:
            if not path:
                continue
            if path.exists():
                self.logger.info("Using adb at %s", path)
                return path

        msg = (
            "adb.exe not found. Install Android platform-tools and set ADB_PATH env var "
            "or config.adb.executable to the full adb.exe path."
        )
        self.logger.error(msg)
        raise FileNotFoundError(msg)
