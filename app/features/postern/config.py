"""Placeholder for Postern config/workflow (kept minimal on purpose)."""

from app.features.postern.set_proxy import set_proxy


def run_poster_workflow(*args, **kwargs):
    """Stub that reports success without performing any actions."""
    set_proxy(*args, **kwargs)
    return True
