from __future__ import annotations

import subprocess
import time
from pathlib import Path
import json
from typing import Iterable, List, Set

from app.core.config import LDPlayerConfig
from app.features.emulator.models import DeviceInstance
from app.adb.client import ADBClient
from app.features.emulator.base import DeviceBackend

_LOGGED_LDCONSOLE_PATHS: Set[str] = set()


class LDPlayerBackend(DeviceBackend):
    """Adapter for LDPlayer instances via ldconsole.exe + ADB."""

    def __init__(self, adb_client: ADBClient, config: LDPlayerConfig, logger):
        self.adb = adb_client
        self.config = config
        self.logger = logger
        self.console = self._resolve_console_path(Path(config.console_path))
        self.last_started_serial: str | None = None
        self.last_started_adb_port: int | None = None

    # Public API ---------------------------------------------------------
    def list_instances(self) -> Iterable[DeviceInstance]:
        output = self._run_console(["list2"])
        if output.returncode != 0:
            self.logger.error("ldconsole list2 failed: %s", output.stderr.strip())
            return []
        return self._parse_list2(output.stdout.splitlines())

    def start(self, name: str) -> bool:
        target = name or self.config.default_instance
        if not target:
            raise ValueError("No LDPlayer instance name provided and no default configured.")

        # reset serial for this launch attempt
        self.last_started_serial = None
        self.last_started_adb_port = None

        adb_before = set(self.adb.devices())

        self.logger.info("Launching LDPlayer '%s' (may take up to 60s)...", target)
        result = self._run_console(["launch", "--name", target])
        if result.returncode != 0:
            self.logger.error("Failed to launch %s: %s", target, result.stderr.strip())
            return False

        if not self._wait_until_started(target, timeout=60):
            self.logger.error("Timed out waiting for LDPlayer '%s' to report started", target)
            return False

        inst = self._get_instance(target)
        if inst:
            self.last_started_adb_port = inst.adb_port
        ok, serial = self._wait_for_adb(adb_before, timeout=60, adb_port=inst.adb_port if inst else None)
        self.last_started_serial = serial
        if not ok:
            self.logger.error("ADB device did not appear for LDPlayer '%s'", target)
            return False

        if serial:
            self.logger.info("LDPlayer '%s' launched; ADB device detected: %s", target, serial)
        else:
            self.logger.info("LDPlayer '%s' launched; ADB device detected.", target)
        return True

    def launch_no_adb(self, name: str, timeout: int = 60) -> bool:
        """Launch instance and wait until Android reported running; do not wait for adb device."""
        target = name or self.config.default_instance
        if not target:
            raise ValueError("No LDPlayer instance name provided and no default configured.")

        # reset tracking
        self.last_started_serial = None
        self.last_started_adb_port = None

        self.logger.info("Launching LDPlayer '%s' (adb skip mode)...", target)
        result = self._run_console(["launch", "--name", target])
        if result.returncode != 0:
            self.logger.error("Failed to launch %s: %s", target, result.stderr.strip())
            return False

        if not self._wait_until_started(target, timeout=timeout):
            self.logger.error("Timed out waiting for LDPlayer '%s' to report started (adb skip mode)", target)
            return False

        inst = self._get_instance(target)
        if inst:
            self.last_started_adb_port = inst.adb_port
        return True

    def stop(self, name: str) -> bool:
        target = name or self.config.default_instance
        if not target:
            raise ValueError("No LDPlayer instance name provided and no default configured.")

        result = self._run_console(["quit", "--name", target])
        if result.returncode != 0:
            self.logger.error("Failed to stop %s: %s", target, result.stderr.strip())
            return False
        self.logger.info("LDPlayer '%s' stop command issued.")
        return True

    # Reset / recreate ---------------------------------------------------
    def hard_reset_instance(
        self,
        name: str | None = None,
        *,
        resolution: tuple[int, int, int] | None = None,
        wait_for_adb: bool = True,
        stop_timeout: int = 60,
        template_name: str | None = None,
        remove_old: bool = False,
    ) -> tuple[bool, dict]:
        """
        Create a fresh LDPlayer instance by cloning from a template and start it.

        Returns (ok, info). info contains:
          - old_instance: requested/original name
          - new_instance: freshly created instance name (on success)
          - serial: adb serial of the new instance (on success)
          - reason: short failure code (on failure)
          - template: template name used
        """

        target = name  # Explicit only; no default fallback to avoid touching template/default unintentionally.

        template = template_name or "LDPlayer_template"
        info = {"old_instance": target, "new_instance": None, "serial": None, "reason": None, "template": template}
        display_target = target if target else "(new-runtime)"
        self.logger.info("Hard reset requested for '%s' using template '%s' (clone strategy)", display_target, template)

        if target and target.lower() == template.lower():
            info["reason"] = "target_is_template"
            self.logger.error("Refusing to reset the template instance itself.")
            return False, info

        # Ensure template exists
        if not self._wait_until_present(template, timeout=5):
            info["reason"] = "template_missing"
            self.logger.error("Template instance '%s' not found.", template)
            return False, info

        # 1) Stop the existing runtime instance only if explicitly provided.
        if target:
            try:
                self.stop(target)
            except Exception as exc:
                self.logger.warning("Stop during hard reset failed (continuing): %s", exc)

            if not self._wait_until_state(target, state="stopped", timeout=stop_timeout):
                info["reason"] = "stop_timeout"
                self.logger.error("Instance '%s' did not report stopped after %ss", target, stop_timeout)
                return False, info

        time.sleep(2.0)  # small buffer before clone

        # capture existing names to detect actual new instance name
        before_names = {inst.name for inst in self.list_instances()}

        # 2) Clone from template to a fresh name (inherits ADB/root/resolution).
        requested_name = self._generate_fresh_name(base="LDPlayer_run")
        clone_ok, clone_summary = self.clone_instance(template, requested_name)

        # Determine actual created name
        after_list = list(self.list_instances())
        after_names = {inst.name for inst in after_list}
        new_candidates = list(after_names - before_names)
        actual_name = requested_name
        if new_candidates:
            # pick the newest candidate (list_instances preserves order from list2)
            for inst in after_list:
                if inst.name in new_candidates:
                    actual_name = inst.name
                    break

        info["new_instance"] = actual_name

        if not self._wait_until_present(actual_name, timeout=30):
            info["reason"] = "clone_not_visible"
            self.logger.error("Cloned instance '%s' not visible after copy. %s", actual_name, clone_summary)
            return False, info
        if not clone_ok:
            self.logger.warning("Proceeding despite clone non-zero exit because instance is visible. %s", clone_summary)

        # optional override resolution AFTER clone if provided
        if resolution:
            self.set_resolution(fresh_name, resolution)

        time.sleep(1.5)  # allow LD to register config before launch

        started = self.start(actual_name) if wait_for_adb else self.launch_no_adb(actual_name)
        if not started:
            info["reason"] = "start_failed"
            return False, info

        # Optional cleanup of old runtime after new one is up
        if target and remove_old:
            try:
                self.stop(target)
            except Exception as exc:
                self.logger.warning("Post-clone stop of old instance '%s' failed: %s", target, exc)
            removed = self._remove_instance(target, timeout=20)
            if removed:
                self.logger.info("Old runtime instance '%s' removed after clone.", target)
            else:
                self.logger.warning("Old runtime instance '%s' could not be removed after clone.", target)

        info["serial"] = self.last_started_serial
        return True, info

    # Instance management ------------------------------------------------
    def create_instance(self, name: str, resolution: tuple[int, int, int] | None = None) -> bool:
        """Create a new LDPlayer instance via ldconsole add, then optionally set resolution."""
        if not name:
            raise ValueError("Instance name cannot be empty.")
        self.logger.info("Creating LDPlayer instance '%s'...", name)
        result = self._run_console(["add", "--name", name])
        summary = self._summarize_result(result)
        if result.returncode != 0:
            self.logger.error("Failed to create instance %s: %s", name, summary)
            return False
        self.logger.info("Instance '%s' created. %s", name, summary)
        # Try to pre-enable adb/root in the new instance config to avoid manual toggles.
        self._force_enable_adb_in_config(name)
        if resolution:
            self.set_resolution(name, resolution)
        return True

    def set_resolution(self, name: str, resolution: tuple[int, int, int]) -> bool:
        """Set resolution: (width, height, dpi)."""
        w, h, dpi = resolution
        self.logger.info("Setting resolution for '%s' to %dx%d (dpi %d)...", name, w, h, dpi)
        result = self._run_console(["modify", "--name", name, "--resolution", f"{w},{h},{dpi}"])
        if result.returncode != 0:
            self.logger.error("Failed to set resolution for %s: %s", name, result.stderr.strip())
            return False
        return True

    def install_app_via_console(self, name: str, apk_path: Path) -> tuple[bool, str]:
        """Install APK using ldconsole installapp (works even if adb device isn't visible)."""
        target = name or self.config.default_instance
        if not target:
            raise ValueError("No LDPlayer instance name provided and no default configured.")
        if not apk_path.exists():
            raise FileNotFoundError(f"APK not found: {apk_path}")
        result = self._run_console(["installapp", "--name", target, "--filename", str(apk_path)])
        if result.returncode != 0:
            msg = (result.stdout + result.stderr).strip()
            self.logger.error("installapp failed for %s: %s", target, msg)
            return False, msg or f"rc={result.returncode}"
        msg = (result.stdout + result.stderr).strip()
        self.logger.info("installapp succeeded for %s: %s", target, msg)
        return True, msg

    def run_app_via_console(self, name: str, package: str) -> tuple[bool, str]:
        """Try to start an app via ldconsole runapp to verify install (non-ADB fallback)."""
        target = name or self.config.default_instance
        if not target:
            raise ValueError("No LDPlayer instance name provided and no default configured.")
        result = self._run_console(["runapp", "--name", target, "--packagename", package])
        if result.returncode != 0:
            msg = (result.stdout + result.stderr).strip()
            self.logger.error("runapp failed for %s (%s): %s", target, package, msg)
            return False, msg or f"rc={result.returncode}"
        msg = (result.stdout + result.stderr).strip()
        self.logger.info("runapp succeeded for %s (%s): %s", target, package, msg)
        return True, msg

    # Internal instance maintenance --------------------------------------
    def clone_instance(self, template: str, new_name: str) -> tuple[bool, str]:
        """Clone an instance from template -> new_name using ldconsole copy."""
        if not template or not new_name:
            raise ValueError("Template and new_name are required for cloning.")
        self.logger.info("Cloning LDPlayer instance '%s' -> '%s' ...", template, new_name)
        result = self._run_console(["copy", "--name", new_name, "--from", template])
        summary = self._summarize_result(result)
        if result.returncode != 0:
            self.logger.warning("Clone command returned non-zero (%s -> %s): %s", template, new_name, summary)
        else:
            self.logger.info("Clone command succeeded (%s -> %s). %s", template, new_name, summary)
        return result.returncode == 0, summary

    def _remove_instance(self, name: str, timeout: int = 30) -> bool:
        """Remove an LDPlayer instance via ldconsole; returns True on success."""
        commands = [
            ["remove", "--name", name],
            ["delete", "--name", name],  # some ldconsole builds use delete
        ]
        for args in commands:
            result = self._run_console(args)
            summary = self._summarize_result(result)
            if result.returncode == 0:
                if self._wait_until_absent(name, timeout=timeout):
                    self.logger.info("Removed LDPlayer instance '%s' using %s. %s", name, args[0], summary)
                    return True
                self.logger.error("ldconsole %s returned success but instance still present after wait. %s", args[0], summary)
                return False
            self.logger.debug("ldconsole %s failed for '%s': %s", args[0], name, summary)
        self.logger.error("Failed to remove LDPlayer instance '%s' using ldconsole.", name)
        return False

    def _wait_until_absent(self, name: str, timeout: int = 30) -> bool:
        start_ts = time.time()
        while time.time() - start_ts < timeout:
            exists = any(inst.name == name for inst in self.list_instances())
            if not exists:
                return True
            time.sleep(1)
        return False

    def _wait_until_state(self, name: str, state: str, timeout: int = 30) -> bool:
        """Wait until list2 reports the given state for the instance."""
        start_ts = time.time()
        desired = state.lower()
        while time.time() - start_ts < timeout:
            for inst in self.list_instances():
                if inst.name == name and inst.state.lower() == desired:
                    return True
            time.sleep(1.5)
        return False

    def _wait_until_present(self, name: str, timeout: int = 30) -> bool:
        start_ts = time.time()
        while time.time() - start_ts < timeout:
            exists = any(inst.name == name for inst in self.list_instances())
            if exists:
                return True
            time.sleep(1.0)
        return False

    def _generate_fresh_name(self, base: str) -> str:
        """Generate a unique fresh instance name based on the base name."""
        base = base or "LDPlayer"
        safe_base = base.replace(" ", "_")
        existing = {inst.name.lower() for inst in self.list_instances()}
        suffix = int(time.time())
        candidate = f"{safe_base}_{suffix}"
        counter = 1
        while candidate.lower() in existing:
            counter += 1
            candidate = f"{safe_base}_{suffix}_{counter}"
        return candidate

    # Helpers ------------------------------------------------------------
    def _run_console(self, args: list[str]) -> subprocess.CompletedProcess:
        cmd = [str(self.console)] + args
        self.logger.debug("ldconsole cmd: %s", " ".join(cmd))
        return subprocess.run(cmd, capture_output=True, text=True, check=False, cwd=self.console.parent)

    def _summarize_result(self, proc: subprocess.CompletedProcess) -> str:
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        parts = [f"rc={proc.returncode}"]
        if out:
            parts.append(f"stdout={out}")
        if err:
            parts.append(f"stderr={err}")
        return " | ".join(parts)

    def _parse_list2(self, lines: List[str]) -> List[DeviceInstance]:
        instances: List[DeviceInstance] = []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            parts = line.split(",")
            title = parts[1] if len(parts) > 1 else "unknown"
            android_started = parts[4] if len(parts) > 4 else "0"
            state = "running" if android_started not in {"0", "-1"} else "stopped"
            adb_port = self._safe_int(parts[5]) if len(parts) > 5 else None
            vbox_port = self._safe_int(parts[6]) if len(parts) > 6 else None
            instances.append(
                DeviceInstance(
                    name=title,
                    backend="ldplayer",
                    state=state,
                    adb_port=adb_port,
                    vbox_port=vbox_port,
                )
            )
        return instances

    def _wait_until_started(self, name: str, timeout: int = 60) -> bool:
        start_ts = time.time()
        while time.time() - start_ts < timeout:
            for inst in self.list_instances():
                if inst.name == name and inst.state == "running":
                    return True
            time.sleep(2)
        return False

    def _wait_for_adb(self, before: Set[str], timeout: int = 60, adb_port: int | None = None) -> tuple[bool, str | None]:
        start_ts = time.time()
        target = self.adb.default_device
        # If we know the port, repeatedly try to connect for the full timeout.
        if adb_port:
            serial = self.wait_for_adb_port(before, adb_port, timeout=timeout, interval=2)
            return (serial is not None), serial
        connect_attempted = False
        while time.time() - start_ts < timeout:
            try:
                current = set(self.adb.devices())
            except FileNotFoundError:
                return False, None
            if target:
                if target in current:
                    return True, target
            else:
                new_devices = current - before
                if new_devices:
                    return True, sorted(new_devices)[0]
            if adb_port and not connect_attempted:
                connect_attempted = True
                self._adb_connect_port(adb_port)
            time.sleep(2)
        return False, None

    def wait_for_adb_port(self, before: Set[str], adb_port: int | None, timeout: int = 90, interval: int = 5) -> str | None:
        """Repeatedly try adb connect to port(s) and return newly detected serial, else None.

        LDPlayer list2 sometimes reports a port that is *not* the real ADB port (e.g. 28528),
        while the actual listener remains on the standard 5555. We therefore try the reported
        port first, then fall back to common LDPlayer/Nox ports.
        """
        if adb_port is None:
            candidate_ports = []
        else:
            candidate_ports = [adb_port]
        # Add common fallback ports (deduped)
        for p in (5555, 62001):
            if p not in candidate_ports:
                candidate_ports.append(p)

        start_ts = time.time()
        idx = 0
        while time.time() - start_ts < timeout:
            port = candidate_ports[idx % len(candidate_ports)]
            self._adb_connect_port(port)
            try:
                devices = self.adb.devices()
                current = set(devices)
            except FileNotFoundError:
                return None
            # If any device is visible, return the first one (even if not "new")
            # to avoid looping forever when the device already existed in `before`.
            if current:
                # Prefer a newly appeared device, else fall back to first visible
                new_devices = current - before
                if new_devices:
                    return sorted(new_devices)[0]
                return sorted(current)[0]
            idx += 1
            time.sleep(interval)
        return None

    def _resolve_console_path(self, configured: Path) -> Path:
        """Resolve ldconsole.exe with fallbacks and a recursive scan under common roots."""
        candidates: List[Path] = []
        if configured and str(configured) != "":
            candidates.append(configured)

        candidates.extend(
            [
                Path(r"C:\LDPlayer\ldconsole.exe"),
                Path(r"C:\LDPlayer\LDPlayer9\ldconsole.exe"),
                Path(r"C:\Program Files\LDPlayer\ldconsole.exe"),
                Path(r"C:\Program Files\LDPlayer\LDPlayer9\ldconsole.exe"),
            ]
        )

        candidates.extend(self._glob_ldconsole(Path(r"C:\LDPlayer")))
        candidates.extend(self._glob_ldconsole(Path(r"C:\Program Files\LDPlayer")))

        for path in candidates:
            if path.exists():
                path_key = str(path)
                if path_key not in _LOGGED_LDCONSOLE_PATHS:
                    self.logger.info("Using ldconsole at %s", path)
                    _LOGGED_LDCONSOLE_PATHS.add(path_key)
                return path

        msg = (
            "ldconsole.exe not found. Please install LDPlayer in C:\\LDPlayer or set LDPLAYER_CONSOLE "
            "/ config.ldplayer.console_path to the full ldconsole.exe path."
        )
        self.logger.error(msg)
        raise FileNotFoundError(msg)

    def _glob_ldconsole(self, root: Path) -> List[Path]:
        if not root.exists():
            return []
        try:
            for found in root.rglob("ldconsole.exe"):
                return [found]
        except Exception:
            return []
        return []

    @staticmethod
    def _safe_int(val: str | None) -> int | None:
        try:
            return int(val) if val is not None else None
        except ValueError:
            return None

    def _adb_connect_port(self, port: int) -> bool:
        """Attempt adb connect to 127.0.0.1:port using adb binary detected by ADBClient."""
        if port is None:
            return False
        try:
            result = subprocess.run(
                [str(self.adb.adb_path), "connect", f"127.0.0.1:{port}"],
                capture_output=True,
                text=True,
                check=False,
            )
            out = (result.stdout + result.stderr).strip().lower()
            self.logger.info("adb connect 127.0.0.1:%s -> %s", port, out or f"rc={result.returncode}")
            return "connected" in out or "already connected" in out or result.returncode == 0
        except Exception as exc:
            self.logger.warning("adb connect failed for port %s: %s", port, exc)
            return False

    def _get_instance(self, name: str) -> DeviceInstance | None:
        for inst in self.list_instances():
            if inst.name == name:
                return inst
        return None

    def _force_enable_adb_in_config(self, name: str) -> None:
        """Force adbDebug and rootMode true in the VM config JSON if present."""
        try:
            config_dir = self.console.parent / "vms" / "config"
            if not config_dir.exists():
                return
            for cfg_path in config_dir.glob("*.config"):
                data = json.loads(cfg_path.read_text(encoding="utf-8") or "{}")
                player = (
                    data.get("statusSettings", {}).get("playerName")
                    or data.get("playerName")
                )
                if not player or player.lower() != name.lower():
                    continue
                changed = False
                basic = data.setdefault("basicSettings", {})
                if basic.get("adbDebug") != 1:
                    basic["adbDebug"] = 1
                    changed = True
                if basic.get("rootMode") is not True:
                    basic["rootMode"] = True
                    changed = True
                if changed:
                    cfg_path.write_text(json.dumps(data, indent=4), encoding="utf-8")
                    self.logger.info("Enabled adbDebug/rootMode in config: %s", cfg_path)
                return
        except Exception as exc:
            self.logger.warning("Unable to force-enable adb in config: %s", exc)
