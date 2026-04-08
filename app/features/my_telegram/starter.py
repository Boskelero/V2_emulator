from __future__ import annotations

from .login_page import open_and_submit_phone, enter_confirmation_code, wait_for_confirmation_code_message


def start_page_stub(*, logger=None):
    if logger:
        logger.info("my.telegram start page stub invoked")
    # Placeholder for future automation
