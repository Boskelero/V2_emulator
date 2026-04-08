from __future__ import annotations

from typing import Optional, Tuple

from app.features.session.pyrogram import build_pyrogram_session


def build_session(session_type: str = "pyrogram", *, logger=None, return_string: bool = False, adb=None, serial=None, backend=None):
    """
    Dispatch session generation by type.

    Returns:
        When return_string=True -> (success, session_string, reason)
        When return_string=False -> success (bool)
    """
    if session_type == "pyrogram":
        return build_pyrogram_session(return_string=return_string, logger=logger, adb=adb, serial=serial, backend=backend)
    # Placeholders for other types
    if logger:
        logger.info("Session build not implemented for type=%s", session_type)
    if return_string:
        return False, None, "not_implemented"
    return False
