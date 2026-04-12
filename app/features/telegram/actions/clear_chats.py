from __future__ import annotations

import hashlib
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Optional

from app.features.fivesim.storage import load_current_account_record, update_account_record
from app.features.telegram.config import load_telegram_config

_BATCH_EXTRA_CHAT_COORDS: list[tuple[int, int]] = [
    (500, 650),
    (500, 810),
    (500, 970),
    (500, 1130),
    (500, 1290),
]


def clear_all_telegram_chats(
    *,
    adb,
    serial,
    logger=None,
    phone_key=None,
    max_deletions=200,
) -> tuple[bool, str | None]:
    """
    Clear Telegram chat list using deterministic coordinate actions with safe stop conditions.
    Manual-only action (not integrated into workflow runner).
    """
    if not adb or not serial:
        return False, "no_adb_or_serial"

    resolved_phone_key = _resolve_phone_key(phone_key)
    max_deletions = max(1, int(max_deletions or 200))

    if logger:
        logger.info(
            "telegram_clear_chats_started phone_key=%s max_deletions=%s",
            resolved_phone_key,
            max_deletions,
        )

    try:
        if not _ensure_telegram_foreground(adb=adb, serial=serial, logger=logger):
            reason = "telegram_not_foreground"
            _persist_clear_state(
                phone_key=resolved_phone_key,
                cleared=False,
                deleted_count=0,
                error=reason,
                logger=logger,
            )
            return False, reason

        # Ensure home list context.
        _tap(adb, serial, 165, 1800, logger, "clear_chats: open Chats tab")
        time.sleep(0.9)

        deleted_count = 0
        same_state_hits = 0
        no_change_cycles = 0
        previous_sig: str | None = None
        stop_reason = "unknown"

        cycle = 0
        while deleted_count < max_deletions:
            cycle += 1
            if logger:
                logger.info("telegram_clear_chats_cycle=%s", cycle)
                logger.info("telegram_clear_chats_batch_started cycle=%s", cycle)

            before_xml = _dump_ui(adb=adb, serial=serial, name=f"tg_clear_before_{cycle}.xml", logger=logger)
            if not _looks_like_chat_home(before_xml):
                _tap(adb, serial, 165, 1800, logger, "clear_chats: re-open Chats tab")
                time.sleep(0.6)
                before_xml = _dump_ui(adb=adb, serial=serial, name=f"tg_clear_before_retry_{cycle}.xml", logger=logger)

            if _chat_list_looks_empty(before_xml):
                stop_reason = "chat_list_empty"
                break

            before_sig = _chat_list_signature(before_xml)
            if previous_sig is not None and before_sig == previous_sig:
                same_state_hits += 1
            else:
                same_state_hits = 0
            previous_sig = before_sig

            if same_state_hits >= 4:
                stop_reason = "same_ui_state_repeated"
                break

            remaining = max_deletions - deleted_count
            selected_count, select_reason = _select_chat_batch(
                adb=adb,
                serial=serial,
                logger=logger,
                cycle=cycle,
                max_select=remaining,
            )
            if logger:
                logger.info("telegram_clear_chats_batch_selected_count=%s", selected_count)
            if select_reason:
                stop_reason = select_reason
                break

            _tap(adb, serial, 840, 150, logger, "clear_chats: tap trash")
            time.sleep(0.5)
            _tap(adb, serial, 820, 1235, logger, "clear_chats: confirm delete chat")
            time.sleep(1.0)

            after_xml = _dump_ui(adb=adb, serial=serial, name=f"tg_clear_after_{cycle}.xml", logger=logger)
            after_sig = _chat_list_signature(after_xml)
            changed = after_sig != before_sig

            if changed:
                batch_deleted = max(1, selected_count)
                deleted_count += batch_deleted
                no_change_cycles = 0
                if logger:
                    logger.info("telegram_clear_chats_batch_deleted_count=%s", batch_deleted)
                    logger.info("telegram_clear_chats_deleted_count=%s", deleted_count)
            else:
                no_change_cycles += 1
                if logger:
                    logger.info(
                        "telegram_clear_chats_no_change cycle=%s no_change_cycles=%s",
                        cycle,
                        no_change_cycles,
                    )

            if _chat_list_looks_empty(after_xml):
                stop_reason = "chat_list_empty"
                break

            if no_change_cycles >= 3:
                stop_reason = "no_deletion_progress"
                break

        if deleted_count >= max_deletions and stop_reason == "unknown":
            stop_reason = "max_deletions_reached"

        if logger:
            logger.info("telegram_clear_chats_stop_reason=%s", stop_reason)

        # If already empty from start, this is still a successful cleanup state.
        success = stop_reason == "chat_list_empty" or deleted_count > 0
        _persist_clear_state(
            phone_key=resolved_phone_key,
            cleared=success,
            deleted_count=deleted_count,
            error=None if success else stop_reason,
            logger=logger,
        )

        if logger:
            logger.info(
                "telegram_clear_chats_completed success=%s deleted_count=%s stop_reason=%s",
                success,
                deleted_count,
                stop_reason,
            )
        return (True, None) if success else (False, stop_reason)
    except Exception as exc:
        reason = f"clear_chats_exception:{exc}"
        _persist_clear_state(
            phone_key=resolved_phone_key,
            cleared=False,
            deleted_count=0,
            error=reason,
            logger=logger,
        )
        if logger:
            logger.warning("telegram_clear_chats_failed phone_key=%s reason=%s", resolved_phone_key, reason)
        return False, reason


def _select_chat_batch(*, adb, serial: str, logger=None, cycle: int, max_select: int) -> tuple[int, str | None]:
    # Enter selection mode with long-press.
    _long_press(adb, serial, 500, 490, duration_ms=600, logger=logger, label="clear_chats: long-press top chat")
    time.sleep(0.5)

    mode_xml = _dump_ui(adb=adb, serial=serial, name=f"tg_clear_select_mode_{cycle}.xml", logger=logger)
    if not _selection_mode_active(mode_xml):
        # Retry once if selection mode did not appear.
        _long_press(adb, serial, 500, 490, duration_ms=600, logger=logger, label="clear_chats: long-press retry")
        time.sleep(0.5)
        mode_xml = _dump_ui(adb=adb, serial=serial, name=f"tg_clear_select_mode_retry_{cycle}.xml", logger=logger)
        if not _selection_mode_active(mode_xml):
            return 0, "selection_mode_not_entered"

    selected = 1
    extra_limit = max(0, min(len(_BATCH_EXTRA_CHAT_COORDS), int(max_select) - 1))
    for idx, (x, y) in enumerate(_BATCH_EXTRA_CHAT_COORDS[:extra_limit], start=1):
        _tap(adb, serial, x, y, logger, f"clear_chats: batch select extra {idx}")
        time.sleep(0.2)
        selected += 1

    ready_xml = _dump_ui(adb=adb, serial=serial, name=f"tg_clear_selection_ready_{cycle}.xml", logger=logger)
    if not _selection_mode_active(ready_xml):
        return selected, "trash_icon_not_visible"

    return selected, None


def _resolve_phone_key(phone_key: str | None) -> str | None:
    if phone_key:
        return phone_key
    current = load_current_account_record() or {}
    return current.get("phone_key")


def _persist_clear_state(*, phone_key: str | None, cleared: bool, deleted_count: int, error: str | None, logger=None) -> None:
    if not phone_key:
        return
    try:
        payload = {
            "telegram": {
                "chats_cleared": cleared,
                "chats_cleared_count": int(deleted_count),
                "chats_cleared_last_error": error,
                "chats_cleared_at": datetime.now(timezone.utc).isoformat() if cleared else None,
            }
        }
        update_account_record(phone_key, payload)
    except Exception as exc:
        if logger:
            logger.debug("telegram_clear_chats persistence failed: %s", exc)


def _ensure_telegram_foreground(*, adb, serial: str, logger=None) -> bool:
    pkg = load_telegram_config().package or "org.telegram.messenger"
    if _is_pkg_visible(adb=adb, serial=serial, pkg=pkg):
        return True

    try:
        adb.shell(f"am start -n {pkg}/.DefaultIcon", device=serial)
        time.sleep(1.5)
    except Exception as exc:
        if logger:
            logger.debug("telegram_clear_chats am start failed: %s", exc)

    if _is_pkg_visible(adb=adb, serial=serial, pkg=pkg):
        return True

    try:
        adb.shell(f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1", device=serial)
        time.sleep(1.8)
    except Exception as exc:
        if logger:
            logger.debug("telegram_clear_chats monkey start failed: %s", exc)

    visible = _is_pkg_visible(adb=adb, serial=serial, pkg=pkg)
    if logger:
        logger.info("telegram_clear_chats_foreground visible=%s pkg=%s", visible, pkg)
    return visible


def _is_pkg_visible(*, adb, serial: str, pkg: str) -> bool:
    try:
        adb.shell("uiautomator dump /sdcard/tg_clear_focus.xml", device=serial)
        xml = adb.shell("cat /sdcard/tg_clear_focus.xml", device=serial) or ""
        return pkg in xml
    except Exception:
        return False


def _tap(adb, serial: str, x: int, y: int, logger=None, label: str = "tap") -> None:
    adb.shell(f"input tap {x} {y}", device=serial)
    if logger:
        logger.info("%s at %s,%s", label, x, y)


def _long_press(adb, serial: str, x: int, y: int, *, duration_ms: int = 600, logger=None, label: str = "long_press") -> None:
    adb.shell(f"input swipe {x} {y} {x} {y} {int(duration_ms)}", device=serial)
    if logger:
        logger.info("%s at %s,%s duration_ms=%s", label, x, y, int(duration_ms))


def _dump_ui(*, adb, serial: str, name: str, logger=None) -> str:
    path = f"/sdcard/{name}"
    try:
        adb.shell(f"uiautomator dump {path}", device=serial)
        return adb.shell(f"cat {path}", device=serial) or ""
    except Exception as exc:
        if logger:
            logger.debug("telegram_clear_chats dump failed (%s): %s", name, exc)
        return ""


def _selection_mode_active(xml: str) -> bool:
    low = (xml or "").lower()
    if re.search(r'resource-id="[^"]*(delete|trash)[^"]*"', low):
        return True
    if "delete chat" in low:
        return True

    for node in _parse_nodes(xml):
        text = (node.get("text") or "").strip().lower()
        if not text:
            continue
        if not any(k in text for k in ("delete", "trash", "remove")):
            continue
        bounds = node.get("bounds")
        if not bounds:
            continue
        _, y1, _, y2 = bounds
        center_y = y1 + ((y2 - y1) // 2)
        if center_y > 320:
            continue
        return True
    return False


def _looks_like_chat_home(xml: str) -> bool:
    low = (xml or "").lower()
    return "chats" in low or "search chats" in low


def _chat_list_looks_empty(xml: str) -> bool:
    low = (xml or "").lower()

    empty_markers = [
        "no chats yet",
        "start messaging",
        "start a new message",
        "your chats will appear here",
    ]
    if any(marker in low for marker in empty_markers):
        return True

    row_count = _count_chat_row_candidates(xml)
    if row_count == 0 and ("search chats" in low or "chats" in low):
        return True
    return False


def _count_chat_row_candidates(xml: str) -> int:
    nodes = _parse_nodes(xml)
    if not nodes:
        return 0

    y_buckets: set[int] = set()
    for node in nodes:
        bounds = node.get("bounds")
        if not bounds:
            continue
        x1, y1, x2, y2 = bounds
        width = x2 - x1
        height = y2 - y1
        center_y = y1 + (height // 2)
        if center_y < 300 or center_y > 1650:
            continue
        if width < 650 or height < 80 or height > 260:
            continue
        if not node.get("clickable"):
            continue
        y_buckets.add(center_y // 30)
    return len(y_buckets)


def _chat_list_signature(xml: str) -> str:
    texts = _extract_relevant_row_texts(xml)
    if texts:
        payload = "|".join(texts[:12])
    else:
        low = (xml or "").lower()
        low = re.sub(r"\d{1,2}:\d{2}", "T", low)
        low = re.sub(r"\d", "0", low)
        low = re.sub(r"\s+", " ", low)
        payload = low[:2200]
    return hashlib.md5(payload.encode("utf-8", errors="ignore")).hexdigest()


def _extract_relevant_row_texts(xml: str) -> list[str]:
    nodes = _parse_nodes(xml)
    out: list[str] = []
    seen: set[str] = set()
    skip = {
        "chats",
        "search chats",
        "settings",
        "account",
        "privacy",
        "security",
        "telegram",
    }

    for node in nodes:
        text = (node.get("text") or "").strip()
        if not text:
            continue
        low = text.lower()
        if low in skip:
            continue
        if len(text) < 2 or len(text) > 60:
            continue
        bounds = node.get("bounds")
        if not bounds:
            continue
        _, y1, _, y2 = bounds
        center_y = y1 + ((y2 - y1) // 2)
        if center_y < 300 or center_y > 1650:
            continue
        cleaned = " ".join(text.split())
        if cleaned.lower() in seen:
            continue
        seen.add(cleaned.lower())
        out.append(cleaned)
    return out


def _parse_nodes(xml: str) -> list[dict]:
    try:
        root = ET.fromstring(xml)
    except Exception:
        return []

    nodes: list[dict] = []
    for el in root.iter("node"):
        text = (el.attrib.get("text") or "").strip()
        desc = (el.attrib.get("content-desc") or "").strip()
        merged = " ".join([p for p in (text, desc) if p]).strip()
        bounds = _parse_bounds(el.attrib.get("bounds") or "")
        nodes.append(
            {
                "text": merged,
                "bounds": bounds,
                "clickable": (el.attrib.get("clickable") or "").lower() == "true",
            }
        )
    return nodes


def _parse_bounds(raw: str) -> Optional[tuple[int, int, int, int]]:
    m = re.search(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", raw)
    if not m:
        return None
    x1, y1, x2, y2 = map(int, m.groups())
    if x2 <= x1 or y2 <= y1:
        return None
    return x1, y1, x2, y2
