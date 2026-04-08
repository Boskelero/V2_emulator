from __future__ import annotations

from typing import Optional


def build_session(session_type: str = "pyrogram", *, logger=None) -> bool:
    """
    Placeholder dispatcher for future session generation.

    session_type: one of ("pyrogram", "telethon", "tdata")
    """
    if logger:
        logger.info("Session build placeholder called (type=%s)", session_type)
    print(f"[session] {session_type} build is not implemented yet.")
    return False

