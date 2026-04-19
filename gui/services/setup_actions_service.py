from __future__ import annotations

from dataclasses import dataclass
import logging
import os

from app.adb.client import ADBClient
from app.core.config import load_config
from app.core.env import load_env_file, upsert_env
from app.features.emulator.ldplayer import LDPlayerBackend


@dataclass(frozen=True)
class SetupActionResult:
    ok: bool
    message: str
    template_name: str
    created: bool = False


class SetupActionsService:
    """
    Explicit setup actions for GUI recovery flows.

    Scope is intentionally narrow in v1:
    - create/repair LDPlayer template instance only
    """

    def __init__(self, *, logger=None):
        self.logger = logger or logging.getLogger("automation.setup_actions")

    def ensure_template(self, *, template_name: str | None = None) -> SetupActionResult:
        load_env_file()
        resolved_template = str(template_name or os.getenv("LDPLAYER_TEMPLATE", "LDPlayer_template") or "LDPlayer_template").strip()
        if not resolved_template:
            resolved_template = "LDPlayer_template"

        try:
            cfg = load_config()
        except Exception as exc:
            return SetupActionResult(
                ok=False,
                message=f"Unable to load configuration: {exc}",
                template_name=resolved_template,
            )

        try:
            adb_client = ADBClient(cfg.adb, self.logger.getChild("adb"))
            backend = LDPlayerBackend(adb_client, cfg.ldplayer, self.logger.getChild("ldplayer"))
        except Exception as exc:
            return SetupActionResult(
                ok=False,
                message=f"Unable to initialize LDPlayer backend: {exc}",
                template_name=resolved_template,
            )

        try:
            instances = list(backend.list_instances())
        except Exception as exc:
            return SetupActionResult(
                ok=False,
                message=f"Unable to read LDPlayer instances: {exc}",
                template_name=resolved_template,
            )

        exists = any(str(getattr(inst, "name", "")).strip().lower() == resolved_template.lower() for inst in instances)
        if exists:
            return SetupActionResult(
                ok=True,
                message=f"Template already exists: {resolved_template}",
                template_name=resolved_template,
                created=False,
            )

        try:
            created = backend.create_instance(resolved_template, resolution=(1080, 1920, 480))
        except Exception as exc:
            return SetupActionResult(
                ok=False,
                message=f"Template creation failed: {exc}",
                template_name=resolved_template,
            )

        if not created:
            return SetupActionResult(
                ok=False,
                message=f"Template creation failed for '{resolved_template}'.",
                template_name=resolved_template,
            )

        try:
            upsert_env({"LDPLAYER_TEMPLATE": resolved_template})
        except Exception as exc:
            self.logger.warning("Failed to persist LDPLAYER_TEMPLATE into .env: %s", exc)

        return SetupActionResult(
            ok=True,
            message=(
                f"Template created: {resolved_template}\n"
                "If needed, open LDPlayer template once and confirm ADB local connection/root are enabled."
            ),
            template_name=resolved_template,
            created=True,
        )

