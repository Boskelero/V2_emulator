from __future__ import annotations


def browser_close_tabs(*, logger=None) -> bool:
    """Placeholder: would close all tabs; currently prints only."""
    msg = "[browser] delete-all-tabs stub (no-op)"
    print(msg)
    if logger:
        logger.info(msg)
    return True
