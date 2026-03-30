from __future__ import annotations

import os
from pathlib import Path
from typing import Dict


ENV_FILE = Path(".env")


def load_env_file() -> None:
    """Load key=value pairs from .env into os.environ (only if file exists)."""
    if not ENV_FILE.exists():
        return
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"')
        os.environ.setdefault(key, val)


def upsert_env(values: Dict[str, str]) -> None:
    """Update .env with provided key/value pairs (preserve existing keys)."""
    current = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            current[k.strip()] = v.strip()
    current.update(values)
    lines = [f"{k}={v}" for k, v in current.items()]
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
