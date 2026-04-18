from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any


try:  # Python 3.11+
    import tomllib  # type: ignore
except ModuleNotFoundError:  # pragma: no cover - fallback
    try:
        import tomli as tomllib  # type: ignore
    except ModuleNotFoundError:  # pragma: no cover
        tomllib = None  # type: ignore


DEFAULT_CONFIG_PATH = Path("config/settings.toml")
DEFAULT_MAX_ATTEMPTS_PER_TARGET = 6
MIN_MAX_ATTEMPTS_PER_TARGET = 1
MAX_MAX_ATTEMPTS_PER_TARGET = 15


@dataclass(frozen=True)
class LoggingConfig:
    level: str
    file_path: Path
    rotate_bytes: int
    backups: int


@dataclass(frozen=True)
class ADBConfig:
    executable: str
    default_device: str | None


@dataclass(frozen=True)
class LDPlayerConfig:
    console_path: str
    default_instance: str


@dataclass(frozen=True)
class WorkflowConfig:
    max_attempts_per_target: int


@dataclass(frozen=True)
class AppConfig:
    logging: LoggingConfig
    adb: ADBConfig
    ldplayer: LDPlayerConfig
    workflow: WorkflowConfig
    source_path: Path


class ConfigLoadError(RuntimeError):
    """Raised when configuration cannot be loaded."""


def _read_toml(path: Path) -> dict[str, Any]:
    if tomllib is None:
        raise ConfigLoadError(
            "tomllib is unavailable. Use Python 3.11+ or install 'tomli' and retry."
        )
    if not path.exists():
        raise ConfigLoadError(f"Config file not found: {path}")
    with path.open("rb") as fh:
        return tomllib.load(fh)


def _env(key: str, default: Any) -> Any:
    value = os.getenv(key)
    return default if value is None or value == "" else value


def _clamp_int(value: Any, *, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except Exception:
        parsed = int(default)
    if parsed < minimum:
        return int(minimum)
    if parsed > maximum:
        return int(maximum)
    return parsed


def load_config(path: Path | None = None) -> AppConfig:
    """Load configuration from TOML plus environment overrides.

    Env keys:
      LOG_LEVEL, LOG_FILE, LOG_ROTATE_BYTES, LOG_BACKUPS
      ADB_PATH, ADB_DEFAULT_DEVICE
      LDPLAYER_CONSOLE, LDPLAYER_INSTANCE
      WORKFLOW_MAX_ATTEMPTS_PER_TARGET
    """
    path = path or Path(os.getenv("APP_CONFIG_PATH", DEFAULT_CONFIG_PATH))
    data = _read_toml(path)

    logging = LoggingConfig(
        level=_env("LOG_LEVEL", data["logging"]["level"]),
        file_path=Path(_env("LOG_FILE", data["logging"]["file_path"])),
        rotate_bytes=int(_env("LOG_ROTATE_BYTES", data["logging"]["rotate_bytes"])),
        backups=int(_env("LOG_BACKUPS", data["logging"]["backups"])),
    )
    adb = ADBConfig(
        executable=_env("ADB_PATH", data["adb"]["executable"]),
        default_device=_env("ADB_DEFAULT_DEVICE", data["adb"].get("default_device")),
    )
    ldplayer = LDPlayerConfig(
        console_path=_env("LDPLAYER_CONSOLE", data["ldplayer"]["console_path"]),
        default_instance=_env(
            "LDPLAYER_INSTANCE", data["ldplayer"]["default_instance"]
        ),
    )
    workflow_data = data.get("workflow") if isinstance(data.get("workflow"), dict) else {}
    workflow = WorkflowConfig(
        max_attempts_per_target=_clamp_int(
            _env(
                "WORKFLOW_MAX_ATTEMPTS_PER_TARGET",
                workflow_data.get("max_attempts_per_target", DEFAULT_MAX_ATTEMPTS_PER_TARGET),
            ),
            default=DEFAULT_MAX_ATTEMPTS_PER_TARGET,
            minimum=MIN_MAX_ATTEMPTS_PER_TARGET,
            maximum=MAX_MAX_ATTEMPTS_PER_TARGET,
        )
    )
    return AppConfig(
        logging=logging,
        adb=adb,
        ldplayer=ldplayer,
        workflow=workflow,
        source_path=path,
    )
