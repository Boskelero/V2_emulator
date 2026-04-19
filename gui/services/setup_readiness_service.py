from __future__ import annotations

from dataclasses import dataclass, field
import logging
import os
from pathlib import Path

from app.adb.client import ADBClient
from app.core.config import load_config
from app.core.env import load_env_file
from app.features.emulator.ldplayer import LDPlayerBackend
from app.features.sockstun.config import load_sockstun_config
from app.features.telegram.config import load_telegram_config
from gui.services.common import project_path


@dataclass(frozen=True)
class SetupCheckResult:
    key: str
    label: str
    ok: bool
    message: str
    detail: str = "-"


@dataclass(frozen=True)
class SetupReadinessReport:
    ready: bool
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    checks: list[SetupCheckResult] = field(default_factory=list)

    def to_run_block_message(self) -> str:
        if self.ready:
            return "Setup readiness passed."
        lines = ["Run blocked: setup is not ready."]
        for item in self.blockers:
            lines.append(f"- {item}")
        return "\n".join(lines)


class _NullADB:
    default_device: str | None = None


class SetupReadinessService:
    """
    Read-only first-run/setup readiness checks for GUI run gating.

    This service intentionally performs detection only. It does not create
    templates, modify emulator state, or write configuration.
    """

    def __init__(self, *, logger=None):
        self.logger = logger or logging.getLogger("automation.setup_readiness")

    def run(self) -> SetupReadinessReport:
        blockers: list[str] = []
        warnings: list[str] = []
        checks: list[SetupCheckResult] = []

        load_env_file()

        cfg = None
        adb_client = None
        ld_backend = None

        try:
            cfg = load_config()
            checks.append(
                SetupCheckResult(
                    key="config",
                    label="Config load",
                    ok=True,
                    message="Configuration loaded.",
                    detail=str(getattr(cfg, "source_path", project_path("config/settings.toml"))),
                )
            )
        except Exception as exc:
            msg = f"Configuration load failed: {exc}"
            blockers.append(msg)
            checks.append(
                SetupCheckResult(
                    key="config",
                    label="Config load",
                    ok=False,
                    message=msg,
                    detail=str(project_path("config/settings.toml")),
                )
            )

        if cfg is not None:
            try:
                adb_client = ADBClient(cfg.adb, self.logger.getChild("adb"))
                checks.append(
                    SetupCheckResult(
                        key="adb",
                        label="ADB executable",
                        ok=True,
                        message="ADB resolved.",
                        detail=str(adb_client.adb_path),
                    )
                )
            except Exception as exc:
                msg = f"ADB executable not found/resolvable: {exc}"
                blockers.append(msg)
                checks.append(
                    SetupCheckResult(
                        key="adb",
                        label="ADB executable",
                        ok=False,
                        message=msg,
                    )
                )
        else:
            checks.append(
                SetupCheckResult(
                    key="adb",
                    label="ADB executable",
                    ok=False,
                    message="Skipped because config did not load.",
                )
            )

        if cfg is not None:
            adb_for_ld = adb_client if adb_client is not None else _NullADB()
            try:
                ld_backend = LDPlayerBackend(adb_for_ld, cfg.ldplayer, self.logger.getChild("ldplayer"))
                checks.append(
                    SetupCheckResult(
                        key="ldconsole",
                        label="LDPlayer console",
                        ok=True,
                        message="LDPlayer console resolved.",
                        detail=str(ld_backend.console),
                    )
                )
            except Exception as exc:
                msg = f"LDPlayer console not found/resolvable: {exc}"
                blockers.append(msg)
                checks.append(
                    SetupCheckResult(
                        key="ldconsole",
                        label="LDPlayer console",
                        ok=False,
                        message=msg,
                    )
                )
        else:
            checks.append(
                SetupCheckResult(
                    key="ldconsole",
                    label="LDPlayer console",
                    ok=False,
                    message="Skipped because config did not load.",
                )
            )

        template_name = str(os.getenv("LDPLAYER_TEMPLATE", "LDPlayer_template") or "LDPlayer_template").strip()
        if ld_backend is not None:
            try:
                instances = list(ld_backend.list_instances())
                exists = any(str(getattr(item, "name", "")).strip().lower() == template_name.lower() for item in instances)
                if exists:
                    checks.append(
                        SetupCheckResult(
                            key="template",
                            label="LDPlayer template",
                            ok=True,
                            message="Template instance found.",
                            detail=template_name,
                        )
                    )
                else:
                    msg = f"LDPlayer template instance not found: {template_name}"
                    blockers.append(msg)
                    checks.append(
                        SetupCheckResult(
                            key="template",
                            label="LDPlayer template",
                            ok=False,
                            message=msg,
                            detail=template_name,
                        )
                    )
            except Exception as exc:
                msg = f"Failed to verify LDPlayer template '{template_name}': {exc}"
                blockers.append(msg)
                checks.append(
                    SetupCheckResult(
                        key="template",
                        label="LDPlayer template",
                        ok=False,
                        message=msg,
                        detail=template_name,
                    )
                )
        else:
            checks.append(
                SetupCheckResult(
                    key="template",
                    label="LDPlayer template",
                    ok=False,
                    message="Skipped because LDPlayer console is unavailable.",
                    detail=template_name,
                )
            )

        sockstun_cfg = load_sockstun_config()
        sockstun_apk = self._resolve_project_path(sockstun_cfg.apk_path)
        sockstun_ok = sockstun_apk.exists()
        if not sockstun_ok:
            blockers.append(f"Sockstun APK missing: {sockstun_apk}")
        checks.append(
            SetupCheckResult(
                key="sockstun_apk",
                label="Sockstun APK",
                ok=sockstun_ok,
                message="Sockstun APK found." if sockstun_ok else "Sockstun APK missing.",
                detail=str(sockstun_apk),
            )
        )

        telegram_cfg = load_telegram_config()
        telegram_apk = self._resolve_project_path(telegram_cfg.apk_path)
        telegram_ok = telegram_apk.exists()
        if not telegram_ok:
            blockers.append(f"Telegram APK missing: {telegram_apk}")
        checks.append(
            SetupCheckResult(
                key="telegram_apk",
                label="Telegram APK",
                ok=telegram_ok,
                message="Telegram APK found." if telegram_ok else "Telegram APK missing.",
                detail=str(telegram_apk),
            )
        )

        return SetupReadinessReport(
            ready=len(blockers) == 0,
            blockers=blockers,
            warnings=warnings,
            checks=checks,
        )

    def _resolve_project_path(self, path_value: str | Path) -> Path:
        path = Path(path_value)
        if path.is_absolute():
            return path
        return project_path(str(path))

