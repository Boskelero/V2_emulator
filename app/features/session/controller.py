from __future__ import annotations

from app.features.session.pyrogram import build_pyrogram_session
from app.features.session.telethon import build_telethon_session


def build_session(session_type: str = "both", *, logger=None, return_string: bool = False, adb=None, serial=None, backend=None):
    """
    Dispatch session generation by type.

    Returns:
        When return_string=True -> (success, session_string, reason)
        When return_string=False -> success (bool)
    """
    resolved = (session_type or "both").strip().lower()

    if resolved == "both":
        if logger:
            logger.info("session_build_mode=both")
            logger.info("session_build_pyrogram_start")

        py_ok, _, py_reason = build_pyrogram_session(
            return_string=True,
            logger=logger,
            adb=adb,
            serial=serial,
            backend=backend,
        )
        if not py_ok:
            reason = f"pyrogram_failed:{py_reason or 'session_build_failed'}"
            if logger:
                logger.warning("session_build_both_failed reason=%s", reason)
            if return_string:
                return False, None, reason
            return False
        if logger:
            logger.info("session_build_pyrogram_success")
            logger.info("session_build_telethon_start")

        te_ok, _, te_reason = build_telethon_session(
            return_string=True,
            logger=logger,
            adb=adb,
            serial=serial,
            backend=backend,
        )
        if not te_ok:
            reason = f"telethon_failed:{te_reason or 'session_build_failed'}"
            if logger:
                logger.warning("session_build_both_failed reason=%s", reason)
            if return_string:
                return False, None, reason
            return False

        if logger:
            logger.info("session_build_telethon_success")
            logger.info("session_build_both_success")
        if return_string:
            return True, "__multi__", None
        return True

    if resolved == "pyrogram":
        return build_pyrogram_session(return_string=return_string, logger=logger, adb=adb, serial=serial, backend=backend)
    if resolved == "telethon":
        return build_telethon_session(return_string=return_string, logger=logger, adb=adb, serial=serial, backend=backend)
    # Placeholders for other types
    if logger:
        logger.info("Session build not implemented for type=%s", resolved)
    if return_string:
        return False, None, "not_implemented"
    return False
