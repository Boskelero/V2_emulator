from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from app.features.fivesim.storage import load_current_account_record, update_account_record
from app.features.session.event_loop import ensure_main_event_loop

VALIDATION_EXPORT_ROOT = Path("sessions")


def validate_pyrogram_session(*, logger=None) -> tuple[dict, bool]:
    """
    Validate current account's Pyrogram session.
    Returns (validation_payload, validation_file_written).
    """
    account = load_current_account_record() or {}
    phone_key = _resolve_phone_key(account)
    payload = _validate_pyrogram_snapshot(account=account, logger=logger, phone_key=phone_key)

    file_written = False
    if phone_key:
        _save_validation_payload(phone_key=phone_key, payload=payload, logger=logger)
        export_dir = VALIDATION_EXPORT_ROOT / phone_key
        file_written = _write_validation_status_file_for_dir(export_dir=export_dir, payload=payload, logger=logger)
        _update_meta_with_validation(export_dir=export_dir, payload=payload, account=account, phone_key=phone_key, logger=logger)

    return payload, file_written


def validate_telethon_session(*, logger=None) -> tuple[dict, bool]:
    """
    Validate current account's Telethon session.
    Returns (validation_payload, validation_file_written).
    """
    account = load_current_account_record() or {}
    phone_key = _resolve_phone_key(account)
    payload = _validate_telethon_snapshot(account=account, logger=logger, phone_key=phone_key)

    file_written = False
    if phone_key:
        _save_telethon_validation_payload(phone_key=phone_key, payload=payload, logger=logger)
        export_dir = VALIDATION_EXPORT_ROOT / phone_key
        file_written = _write_telethon_validation_status_file_for_dir(
            export_dir=export_dir,
            payload=payload,
            logger=logger,
        )
        _update_meta_with_telethon_validation(
            export_dir=export_dir,
            payload=payload,
            account=account,
            phone_key=phone_key,
            logger=logger,
        )

    return payload, file_written


def validate_all_pyrogram_sessions(
    *,
    logger=None,
    progress_callback: Callable[[str, str, Optional[str], Optional[str]], None] | None = None,
) -> dict:
    """
    Validate all Pyrogram sessions found under sessions/<phone_key>/account.json.
    Returns summary dict with per-account results.
    """
    session_dirs = list(_iter_session_account_dirs(VALIDATION_EXPORT_ROOT))
    results: list[dict] = []

    for session_dir in session_dirs:
        phone_key = session_dir.name
        account = _load_account_snapshot_from_export(session_dir)
        if account is None:
            if callable(progress_callback):
                progress_callback("start", phone_key, None, None)
            payload = {
                "status": "error",
                "checked_at": datetime.now(timezone.utc).isoformat(),
                "reason": "account_json_missing_or_invalid",
            }
            _write_validation_status_file_for_dir(export_dir=session_dir, payload=payload, logger=logger)
            _update_meta_with_validation(export_dir=session_dir, payload=payload, account=None, phone_key=phone_key, logger=logger)
            results.append({"phone_key": phone_key, "status": "error", "reason": payload["reason"]})
            if callable(progress_callback):
                progress_callback("done", phone_key, "error", payload["reason"])
            continue

        if not _has_backend_session_string(account, backend="pyrogram"):
            if logger:
                logger.info("pyrogram_bulk_validation_skip_missing_session phone_key=%s", phone_key)
            continue

        if callable(progress_callback):
            progress_callback("start", phone_key, None, None)

        payload = _validate_pyrogram_snapshot(account=account, logger=logger, phone_key=phone_key)
        existing_payload = account.get("pyrogram_validation") if isinstance(account.get("pyrogram_validation"), dict) else None
        final_payload = payload

        if _is_pyrogram_missing_payload(payload) and _is_valid_payload(existing_payload):
            final_payload = existing_payload or payload
            if logger:
                logger.warning("Skipping validation due to pyrogram_missing phone_key=%s", phone_key)
        else:
            account["pyrogram_validation"] = payload
            _write_account_snapshot(session_dir=session_dir, account=account, logger=logger)
            _write_validation_status_file_for_dir(export_dir=session_dir, payload=payload, logger=logger)
            _update_meta_with_validation(export_dir=session_dir, payload=payload, account=account, phone_key=phone_key, logger=logger)

        status = final_payload.get("status") or "error"
        reason = final_payload.get("reason")
        results.append({"phone_key": phone_key, "status": status, "reason": reason})
        if callable(progress_callback):
            progress_callback("done", phone_key, status, reason)

    summary = {
        "total": len(results),
        "valid": sum(1 for item in results if item.get("status") == "valid"),
        "invalid": sum(1 for item in results if item.get("status") == "invalid"),
        "error": sum(1 for item in results if item.get("status") == "error"),
        "results": results,
    }
    return summary


def validate_all_telethon_sessions(
    *,
    logger=None,
    progress_callback: Callable[[str, str, Optional[str], Optional[str]], None] | None = None,
) -> dict:
    """
    Validate all Telethon sessions found under sessions/<phone_key>/account.json.
    Returns summary dict with per-account results.
    """
    session_dirs = list(_iter_session_account_dirs(VALIDATION_EXPORT_ROOT))
    results: list[dict] = []

    for session_dir in session_dirs:
        phone_key = session_dir.name
        account = _load_account_snapshot_from_export(session_dir)
        if account is None:
            if callable(progress_callback):
                progress_callback("start", phone_key, None, None)
            payload = {
                "status": "error",
                "checked_at": datetime.now(timezone.utc).isoformat(),
                "reason": "account_json_missing_or_invalid",
            }
            _write_telethon_validation_status_file_for_dir(export_dir=session_dir, payload=payload, logger=logger)
            _update_meta_with_telethon_validation(
                export_dir=session_dir,
                payload=payload,
                account=None,
                phone_key=phone_key,
                logger=logger,
            )
            results.append({"phone_key": phone_key, "status": "error", "reason": payload["reason"]})
            if callable(progress_callback):
                progress_callback("done", phone_key, "error", payload["reason"])
            continue

        if not _has_backend_session_string(account, backend="telethon"):
            if logger:
                logger.info("telethon_bulk_validation_skip_missing_session phone_key=%s", phone_key)
            continue

        if callable(progress_callback):
            progress_callback("start", phone_key, None, None)

        payload = _validate_telethon_snapshot(account=account, logger=logger, phone_key=phone_key)
        existing_payload = account.get("telethon_validation") if isinstance(account.get("telethon_validation"), dict) else None
        final_payload = payload

        if _is_telethon_missing_payload(payload) and _is_valid_payload(existing_payload):
            final_payload = existing_payload or payload
            if logger:
                logger.warning("Skipping validation due to telethon_missing phone_key=%s", phone_key)
        else:
            account["telethon_validation"] = payload
            _write_account_snapshot(session_dir=session_dir, account=account, logger=logger)
            _write_telethon_validation_status_file_for_dir(export_dir=session_dir, payload=payload, logger=logger)
            _update_meta_with_telethon_validation(
                export_dir=session_dir,
                payload=payload,
                account=account,
                phone_key=phone_key,
                logger=logger,
            )

        status = final_payload.get("status") or "error"
        reason = final_payload.get("reason")
        results.append({"phone_key": phone_key, "status": status, "reason": reason})
        if callable(progress_callback):
            progress_callback("done", phone_key, status, reason)

    summary = {
        "total": len(results),
        "valid": sum(1 for item in results if item.get("status") == "valid"),
        "invalid": sum(1 for item in results if item.get("status") == "invalid"),
        "error": sum(1 for item in results if item.get("status") == "error"),
        "results": results,
    }
    return summary


def _validate_pyrogram_snapshot(*, account: dict, logger=None, phone_key: str | None = None) -> dict:
    checked_at = datetime.now(timezone.utc).isoformat()
    resolved_phone_key = phone_key or _resolve_phone_key(account)
    phone_number = account.get("phone_number")
    mt = account.get("my_telegram") or {}
    api_id = mt.get("api_id")
    api_hash = mt.get("api_hash")
    session_string = (account.get("pyrogram") or {}).get("session_string")

    if not resolved_phone_key:
        return {"status": "error", "checked_at": checked_at, "reason": "missing_phone_key"}
    if not session_string:
        return {"status": "error", "checked_at": checked_at, "reason": "missing_session_string"}
    if not api_id or not api_hash:
        return {"status": "error", "checked_at": checked_at, "reason": "missing_api_credentials"}

    if logger:
        logger.info("pyrogram_validation_started phone_key=%s", resolved_phone_key)

    try:
        from pyrogram import Client
    except Exception as exc:  # pragma: no cover - optional dep
        return {
            "status": "error",
            "checked_at": checked_at,
            "reason": f"pyrogram_missing:{exc}",
        }

    app = Client(
        name=":memory:",
        api_id=int(api_id),
        api_hash=str(api_hash),
        session_string=str(session_string),
        in_memory=True,
        phone_number=str(phone_number) if phone_number else None,
    )

    try:
        connected = app.connect()
        if logger:
            logger.info("pyrogram_validation_connected phone_key=%s connected=%s", resolved_phone_key, connected)
        me = app.get_me()
        return {
            "status": "valid",
            "checked_at": checked_at,
            "reason": None,
            "user_id": getattr(me, "id", None),
            "username": getattr(me, "username", None),
            "first_name": getattr(me, "first_name", None),
        }
    except Exception as exc:
        status, reason = _classify_validation_error(exc)
        if logger:
            logger.warning("pyrogram_validation_failed phone_key=%s status=%s reason=%s", resolved_phone_key, status, reason)
        return {
            "status": status,
            "checked_at": checked_at,
            "reason": reason,
        }
    finally:
        try:
            app.disconnect()
        except Exception:
            pass


def _validate_telethon_snapshot(*, account: dict, logger=None, phone_key: str | None = None) -> dict:
    checked_at = datetime.now(timezone.utc).isoformat()
    resolved_phone_key = phone_key or _resolve_phone_key(account)
    mt = account.get("my_telegram") or {}
    api_id = mt.get("api_id")
    api_hash = mt.get("api_hash")
    session_string = (account.get("telethon") or {}).get("session_string")

    if not resolved_phone_key:
        return {"status": "error", "checked_at": checked_at, "reason": "missing_phone_key"}
    if not session_string:
        return {"status": "error", "checked_at": checked_at, "reason": "missing_session_string"}
    if not api_id or not api_hash:
        return {"status": "error", "checked_at": checked_at, "reason": "missing_api_credentials"}

    if logger:
        logger.info("telethon_validation_started phone_key=%s", resolved_phone_key)

    try:
        from telethon import TelegramClient
        from telethon.sessions import StringSession
    except Exception as exc:  # pragma: no cover - optional dep
        return {
            "status": "error",
            "checked_at": checked_at,
            "reason": f"telethon_missing:{exc}",
        }

    ensure_main_event_loop()
    try:
        payload = asyncio.run(
            _validate_telethon_snapshot_async(
                TelegramClient=TelegramClient,
                StringSession=StringSession,
                api_id=int(api_id),
                api_hash=str(api_hash),
                session_string=str(session_string),
                checked_at=checked_at,
                logger=logger,
                phone_key=str(resolved_phone_key),
            )
        )
    finally:
        ensure_main_event_loop()
    return payload


async def _validate_telethon_snapshot_async(
    *,
    TelegramClient,
    StringSession,
    api_id: int,
    api_hash: str,
    session_string: str,
    checked_at: str,
    logger=None,
    phone_key: str | None = None,
) -> dict:
    client = TelegramClient(StringSession(session_string), int(api_id), str(api_hash))
    try:
        await client.connect()
        me = await client.get_me()
        if not me:
            return {
                "status": "invalid",
                "checked_at": checked_at,
                "reason": "unauthorized",
            }
        return {
            "status": "valid",
            "checked_at": checked_at,
            "reason": None,
            "user_id": getattr(me, "id", None),
            "username": getattr(me, "username", None),
            "first_name": getattr(me, "first_name", None),
        }
    except Exception as exc:
        status, reason = _classify_validation_error(exc)
        if logger:
            logger.warning("telethon_validation_failed phone_key=%s status=%s reason=%s", phone_key, status, reason)
        return {
            "status": status,
            "checked_at": checked_at,
            "reason": reason,
        }
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass


def _save_validation_payload(*, phone_key: str, payload: dict, logger=None) -> None:
    try:
        update_account_record(phone_key, {"pyrogram_validation": payload})
        if logger:
            logger.info("pyrogram_validation_saved phone_key=%s status=%s", phone_key, payload.get("status"))
    except Exception as exc:
        if logger:
            logger.warning("pyrogram_validation_save_failed phone_key=%s error=%s", phone_key, exc)


def _save_telethon_validation_payload(*, phone_key: str, payload: dict, logger=None) -> None:
    try:
        update_account_record(phone_key, {"telethon_validation": payload})
        if logger:
            logger.info("telethon_validation_saved phone_key=%s status=%s", phone_key, payload.get("status"))
    except Exception as exc:
        if logger:
            logger.warning("telethon_validation_save_failed phone_key=%s error=%s", phone_key, exc)


def _write_validation_status_file_for_dir(*, export_dir: Path, payload: dict, logger=None) -> bool:
    try:
        export_dir.mkdir(parents=True, exist_ok=True)
        status = payload.get("status") or "error"
        checked_at = payload.get("checked_at") or datetime.now(timezone.utc).isoformat()
        reason = payload.get("reason")
        user_id = payload.get("user_id")
        username = payload.get("username")
        first_name = payload.get("first_name")
        lines = [
            f"Status: {status}",
            f"Checked At: {checked_at}",
            f"Reason: {reason if reason else 'none'}",
            f"User ID: {user_id if user_id is not None else 'none'}",
            f"Username: {username if username else 'none'}",
            f"First Name: {first_name if first_name else 'none'}",
            "",
        ]
        (export_dir / "pyrogram_validation.txt").write_text("\n".join(lines), encoding="utf-8")
        if logger:
            logger.info("pyrogram_validation_file_written path=%s", export_dir / "pyrogram_validation.txt")
        return True
    except Exception as exc:
        if logger:
            logger.warning("pyrogram_validation_file_failed dir=%s error=%s", export_dir, exc)
        return False


def _write_telethon_validation_status_file_for_dir(*, export_dir: Path, payload: dict, logger=None) -> bool:
    try:
        export_dir.mkdir(parents=True, exist_ok=True)
        status = payload.get("status") or "error"
        checked_at = payload.get("checked_at") or datetime.now(timezone.utc).isoformat()
        reason = payload.get("reason")
        user_id = payload.get("user_id")
        username = payload.get("username")
        first_name = payload.get("first_name")
        lines = [
            f"Status: {status}",
            f"Checked At: {checked_at}",
            f"Reason: {reason if reason else 'none'}",
            f"User ID: {user_id if user_id is not None else 'none'}",
            f"Username: {username if username else 'none'}",
            f"First Name: {first_name if first_name else 'none'}",
            "",
        ]
        (export_dir / "telethon_validation.txt").write_text("\n".join(lines), encoding="utf-8")
        if logger:
            logger.info("telethon_validation_file_written path=%s", export_dir / "telethon_validation.txt")
        return True
    except Exception as exc:
        if logger:
            logger.warning("telethon_validation_file_failed dir=%s error=%s", export_dir, exc)
        return False


def _iter_session_account_dirs(root: Path):
    if not root.exists():
        return
    for item in sorted(root.iterdir(), key=lambda p: p.name):
        if not item.is_dir():
            continue
        if (item / "account.json").exists():
            yield item


def _load_account_snapshot_from_export(session_dir: Path) -> dict | None:
    path = session_dir / "account.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8") or "{}")
    except Exception:
        return None


def _write_account_snapshot(*, session_dir: Path, account: dict, logger=None) -> None:
    path = session_dir / "account.json"
    try:
        path.write_text(json.dumps(account, ensure_ascii=False, indent=2), encoding="utf-8")
        if logger:
            logger.info("session_validation_account_snapshot_written path=%s", path)
    except Exception as exc:
        if logger:
            logger.warning("session_validation_account_snapshot_failed path=%s error=%s", path, exc)


def _update_meta_with_validation(
    *,
    export_dir: Path,
    payload: dict,
    account: dict | None,
    phone_key: str,
    logger=None,
) -> None:
    meta_path = export_dir / "meta.txt"
    lines: list[str]
    if meta_path.exists():
        try:
            lines = meta_path.read_text(encoding="utf-8").splitlines()
        except Exception:
            lines = []
    else:
        created_at = _resolve_created_at(account)
        has_f2a = "yes" if _has_f2a(account) else "no"
        lines = [
            f"Phone: {phone_key}",
            f"Session Types: {_resolve_session_types(account, fallback='Pyrogram')}",
            f"Created At: {created_at}",
            f"Has F2A: {has_f2a}",
        ]

    _upsert_meta_line(lines, "Last Validation Status", str(payload.get("status") or "error"))
    _upsert_meta_line(lines, "Last Checked At", str(payload.get("checked_at") or datetime.now(timezone.utc).isoformat()))

    try:
        meta_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if logger:
            logger.info("pyrogram_validation_meta_written path=%s", meta_path)
    except Exception as exc:
        if logger:
            logger.warning("pyrogram_validation_meta_failed path=%s error=%s", meta_path, exc)


def _update_meta_with_telethon_validation(
    *,
    export_dir: Path,
    payload: dict,
    account: dict | None,
    phone_key: str,
    logger=None,
) -> None:
    meta_path = export_dir / "meta.txt"
    lines: list[str]
    if meta_path.exists():
        try:
            lines = meta_path.read_text(encoding="utf-8").splitlines()
        except Exception:
            lines = []
    else:
        created_at = _resolve_created_at(account)
        has_f2a = "yes" if _has_f2a(account) else "no"
        lines = [
            f"Phone: {phone_key}",
            f"Session Types: {_resolve_session_types(account, fallback='Telethon')}",
            f"Created At: {created_at}",
            f"Has F2A: {has_f2a}",
        ]

    _upsert_meta_line(lines, "Last Telethon Validation Status", str(payload.get("status") or "error"))
    _upsert_meta_line(
        lines,
        "Last Telethon Checked At",
        str(payload.get("checked_at") or datetime.now(timezone.utc).isoformat()),
    )

    try:
        meta_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if logger:
            logger.info("telethon_validation_meta_written path=%s", meta_path)
    except Exception as exc:
        if logger:
            logger.warning("telethon_validation_meta_failed path=%s error=%s", meta_path, exc)


def _upsert_meta_line(lines: list[str], key: str, value: str) -> None:
    prefix = f"{key}:"
    for idx, line in enumerate(lines):
        if line.startswith(prefix):
            lines[idx] = f"{key}: {value}"
            return
    lines.append(f"{key}: {value}")


def _resolve_phone_key(account: dict | None) -> str | None:
    if not isinstance(account, dict):
        return None
    phone_key = account.get("phone_key")
    if phone_key:
        return str(phone_key)
    phone_number = account.get("phone_number")
    if phone_number:
        return str(phone_number).lstrip("+")
    return None


def _has_backend_session_string(account: dict | None, *, backend: str) -> bool:
    if not isinstance(account, dict):
        return False
    block = account.get(backend)
    return isinstance(block, dict) and bool(str(block.get("session_string") or "").strip())


def _resolve_created_at(account: dict | None) -> str:
    if isinstance(account, dict):
        pyrogram = account.get("pyrogram")
        if isinstance(pyrogram, dict):
            saved_at = pyrogram.get("session_saved_at")
            if saved_at:
                return str(saved_at)
        telethon = account.get("telethon")
        if isinstance(telethon, dict):
            saved_at = telethon.get("session_saved_at")
            if saved_at:
                return str(saved_at)
    return datetime.now(timezone.utc).isoformat()


def _resolve_session_types(account: dict | None, *, fallback: str = "Pyrogram") -> str:
    labels: list[str] = []
    if isinstance(account, dict):
        pyrogram = account.get("pyrogram")
        if isinstance(pyrogram, dict) and pyrogram.get("session_string"):
            labels.append("Pyrogram")
        telethon = account.get("telethon")
        if isinstance(telethon, dict) and telethon.get("session_string"):
            labels.append("Telethon")
    if not labels:
        labels.append(fallback)
    return ", ".join(labels)


def _has_f2a(account: dict | None) -> bool:
    if not isinstance(account, dict):
        return False
    telegram = account.get("telegram") or {}
    candidates = [
        telegram.get("two_step_password") if isinstance(telegram, dict) else None,
        account.get("telegram_two_step_password"),
        account.get("two_step_password"),
    ]
    for value in candidates:
        if value is None:
            continue
        if str(value).strip():
            return True
    return False


def _classify_validation_error(exc: Exception) -> tuple[str, str]:
    text = f"{type(exc).__name__}: {exc}".lower()

    invalid_markers = (
        "auth_key_unregistered",
        "authkeyunregistered",
        "auth key unregistered",
        "session_revoked",
        "session revoked",
        "session_expired",
        "session expired",
        "unauthorized",
        "auth key",
        "user_deactivated",
        "user deactivated",
    )
    if any(marker in text for marker in invalid_markers):
        return "invalid", "unauthorized"

    if "floodwait" in text or "flood wait" in text:
        return "error", "floodwait"

    network_markers = (
        "timeout",
        "timed out",
        "network",
        "connection",
        "refused",
        "temporary",
        "dns",
        "unreachable",
        "proxy",
    )
    if any(marker in text for marker in network_markers):
        return "error", "network_error"

    return "error", "unknown_error"


def _is_pyrogram_missing_payload(payload: dict | None) -> bool:
    if not isinstance(payload, dict):
        return False
    reason = str(payload.get("reason") or "").lower()
    return (payload.get("status") == "error") and ("pyrogram_missing" in reason)


def _is_telethon_missing_payload(payload: dict | None) -> bool:
    if not isinstance(payload, dict):
        return False
    reason = str(payload.get("reason") or "").lower()
    return (payload.get("status") == "error") and ("telethon_missing" in reason)


def _is_valid_payload(payload: dict | None) -> bool:
    return isinstance(payload, dict) and (payload.get("status") == "valid")
