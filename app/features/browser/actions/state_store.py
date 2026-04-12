from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict


STATE_DIR = Path("data/runtime/browser_state")


def load_browser_state(emulator_name: str, logger=None) -> Dict[str, Any]:
    path = _state_path_for_emulator(emulator_name)
    data: Dict[str, Any] = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8") or "{}")
        except Exception as exc:
            data = {}
            if logger:
                logger.warning("Failed to parse browser state %s: %s", path, exc)

    merged = _merge_defaults(data, emulator_name)
    return merged


def save_browser_state(emulator_name: str, data: Dict[str, Any], logger=None) -> None:
    path = _state_path_for_emulator(emulator_name)
    payload = _merge_defaults(data, emulator_name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if logger:
        logger.info("Browser state saved: %s", path)


def mark_browser_configured(emulator_name: str, logger=None) -> Dict[str, Any]:
    data = load_browser_state(emulator_name, logger=logger)
    browser = data.setdefault("browser", {})
    browser["configured"] = True
    if not browser.get("first_enter_done_at"):
        browser["first_enter_done_at"] = _utc_now_iso()
    save_browser_state(emulator_name, data, logger=logger)
    return data


def record_browser_warmup_run(
    emulator_name: str,
    *,
    run_seconds: int,
    succeeded_actions: int,
    warmed_up: bool,
    logger=None,
) -> Dict[str, Any]:
    data = load_browser_state(emulator_name, logger=logger)
    browser = data.setdefault("browser", {})
    warmup = browser.setdefault("warmup", {})

    prev_runs = int(warmup.get("warmup_runs", 0) or 0)
    prev_total = int(warmup.get("total_warmup_seconds", 0) or 0)
    previously_warmed = bool(warmup.get("is_warmed_up", False))

    warmup["warmup_runs"] = prev_runs + 1
    warmup["total_warmup_seconds"] = prev_total + max(0, int(run_seconds))
    warmup["last_warmup_at"] = _utc_now_iso()
    warmup["last_run_seconds"] = max(0, int(run_seconds))
    warmup["last_run_succeeded_actions"] = max(0, int(succeeded_actions))
    warmup["is_warmed_up"] = bool(warmed_up or previously_warmed)

    save_browser_state(emulator_name, data, logger=logger)
    return data


def is_browser_configured(emulator_name: str, logger=None) -> bool:
    data = load_browser_state(emulator_name, logger=logger)
    return bool(data.get("browser", {}).get("configured", False))


def _state_path_for_emulator(emulator_name: str) -> Path:
    safe = _safe_emulator_name(emulator_name)
    return STATE_DIR / f"{safe}.json"


def _safe_emulator_name(name: str | None) -> str:
    raw = (name or "default_emulator").strip().lower()
    safe = re.sub(r"[^a-z0-9._-]+", "_", raw)
    safe = safe.strip("._-")
    return safe or "default_emulator"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _merge_defaults(data: Dict[str, Any], emulator_name: str) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "emulator_name": emulator_name,
        "browser": {
            "configured": False,
            "first_enter_done_at": None,
            "warmup": {
                "is_warmed_up": False,
                "last_warmup_at": None,
                "warmup_runs": 0,
                "total_warmup_seconds": 0,
            },
        },
    }
    return _deep_merge(base, data or {})


def _deep_merge(base: Dict[str, Any], incoming: Dict[str, Any]) -> Dict[str, Any]:
    result = dict(base)
    for key, value in incoming.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result
