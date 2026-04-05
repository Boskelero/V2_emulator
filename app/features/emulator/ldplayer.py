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

    # Instance management ------------------------------------------------
    def create_instance(self, name: str, resolution: tuple[int, int, int] | None = None) -> bool:
        """Create a new LDPlayer instance via ldconsole add, then optionally set resolution."""
        if not name:
            raise ValueError("Instance name cannot be empty.")
        self.logger.info("Creating LDPlayer instance '%s'...", name)
        result = self._run_console(["add", "--name", name])
        if result.returncode != 0:
            self.logger.error("Failed to create instance %s: %s", name, result.stderr.strip())
            return False
        self.logger.info("Instance '%s' created.")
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

    # Helpers ------------------------------------------------------------
    def _run_console(self, args: list[str]) -> subprocess.CompletedProcess:
        cmd = [str(self.console)] + args
        self.logger.debug("ldconsole cmd: %s", " ".join(cmd))
        return subprocess.run(cmd, capture_output=True, text=True, check=False, cwd=self.console.parent)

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
                self.logger.info("Using ldconsole at %s", path)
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
