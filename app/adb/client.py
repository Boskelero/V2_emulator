from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from app.core.config import ADBConfig

# Preferred default path for this workstation (falls back if PATH missing)
DEFAULT_ADB_PATH = Path(r"C:\Users\boske\AppData\Local\Android\Sdk\platform-tools\adb.exe")
_LOGGED_ADB_PATHS: set[str] = set()


def resolve_adb_path(configured: str | Path | None = None, logger=None) -> Path:
    """Resolve adb.exe using config/env, PATH, and common install paths.

    Order of preference:
      1) Explicit configured path (config or .env ADB_PATH)
      2) ANDROID_HOME / ANDROID_SDK_ROOT (platform-tools)
      3) Windows PATH (where/which adb)
      4) Known local default (DEFAULT_ADB_PATH)
      5) Other common install locations
    """

    def _log(level: str, msg: str, *args):
        if logger:
            getattr(logger, level, lambda *_: None)(msg, *args)

    candidates: list[Path] = []

    def _add(path_like):
        if not path_like:
            return
        p = Path(path_like)
        if p not in candidates:
            candidates.append(p)

    configured_path = Path(configured) if configured else None
    if configured_path and str(configured_path) not in {"", "adb"}:
        _add(configured_path)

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
            _add(p)
        else:
            _add(p / "platform-tools" / "adb.exe")

    # PATH lookup (where + shutil.which) keeps PATH second after explicit config/env
    creation_flag = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        where_out = subprocess.run(
            ["where", "adb"], capture_output=True, text=True, check=False, creationflags=creation_flag
        )
        for line in where_out.stdout.splitlines():
            _add(line.strip())
    except Exception:
        pass

    path_adb = shutil.which("adb")
    if path_adb:
        _add(Path(path_adb))

    # Known local default (requested)
    _add(DEFAULT_ADB_PATH)

    # Other common defaults
    _add(Path(r"C:\Android\platform-tools\adb.exe"))
    _add(Path(r"C:\Program Files\Android\platform-tools\adb.exe"))
    _add(Path(r"C:\Program Files (x86)\Android\platform-tools\adb.exe"))
    _add(Path(os.path.expanduser(r"~\AppData\Local\Android\Sdk\platform-tools\adb.exe")))

    for path in candidates:
        if path and path.exists():
            path_key = str(path)
            if path_key not in _LOGGED_ADB_PATHS:
                _log("info", "Using adb at %s", path)
                _LOGGED_ADB_PATHS.add(path_key)
            return path

    msg = (
        "adb.exe not found. Install Android platform-tools, then either:\n"
        f" - set ADB_PATH to the full path (e.g. {DEFAULT_ADB_PATH})\n"
        " - or add platform-tools to your PATH and retry."
    )
    _log("error", msg)
    raise FileNotFoundError(msg)


class ADBClient:
    """Thin wrapper around adb CLI with auto-path resolution."""

    def __init__(self, config: ADBConfig, logger):
        self.logger = logger
        self.adb_path = resolve_adb_path(Path(config.executable), logger)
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

    def version(self) -> str:
        """Return raw adb version string."""
        result = self._run(["version"])
        return (result.stdout or result.stderr or "").strip()

    def shell(
        self,
        command: str,
        device: str | None = None,
        *,
        timeout: float | None = None,
        return_proc: bool = False,
    ):
        target = device or self.default_device
        args = ["-s", target, "shell", command] if target else ["shell", command]
        result = self._run(args, timeout=timeout)
        return result if return_proc else result.stdout

    # Internal helpers -------------------------------------------------
    def _run(self, args: list[str], timeout: float | None = None) -> subprocess.CompletedProcess:
        cmd = [str(self.adb_path)] + args
        self.logger.debug("ADB cmd: %s", " ".join(cmd))
        # Explicit utf-8 with replacement to avoid Windows cp1252 decode errors on adb output
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=timeout,
        )
