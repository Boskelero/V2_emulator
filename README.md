# LDPlayer Automation Base (Python CLI)

A minimal CLI that manages LDPlayer 9 instances, installs Postern, and provides a thin automation scaffold.

## Requirements
- Windows, Python 3.11+
- LDPlayer 9 (default C:\LDPlayer\LDPlayer9\ldconsole.exe)
- Android platform-tools (adb) installed

## Quick start
1) `python -m venv .venv && .\.venv\Scripts\activate`
2) `pip install -r requirements.txt`
3) `python main.py`
   - If prompted, paste the full path to `adb.exe` (saved to `.env`).
   - If no instances exist, allow auto-create. Resolution is set to 1080x1920, dpi 480.
4) In LDPlayer: **Settings → Other settings → ADB debugging → Open local connection**, enable **Root permission**, save, and restart the emulator once.
5) Run `python main.py` again → option **10** to start/stop + verify ADB and auto-install Postern.

## Daily use
- `python main.py`
- Option **10**: start/stop instance, wait for ADB, install/launch Postern (uses adb when available, ldconsole fallback otherwise).
- Option **4**: list/start/stop instances.
- Logs: detailed logs stay in `logs/app.log`; console shows only warnings/errors plus concise status prints.

## Configuration
- `.env` is auto-created with `ADB_PATH`, `LDPLAYER_CONSOLE`, `LDPLAYER_INSTANCE`, `POSTERN_APK`, `POSTERN_PACKAGE`.
- Default settings live in `config/settings.toml`.
- To avoid pinning the wrong device, leave `ADB_DEFAULT_DEVICE` blank unless you explicitly want to target a specific serial.

## Troubleshooting
- If ADB won’t connect: confirm the adb port via `ldconsole.exe list2` (6th column) and `adb connect 127.0.0.1:<port>`; ensure Windows Firewall allows `adb.exe` and `LDPlayer*.exe`.
- Postern not visible: rerun option **10**; it will re-check ADB, install, and launch. You can also run `ldconsole.exe installapp --name <instance> --filename config/postern.apk`.
- Verbose logs: see `logs/app.log` for full INFO/DEBUG traces.

## Manual ldconsole reference
- List: `ldconsole.exe list2`
- Create: `ldconsole.exe add --name MyPhone`
- Set resolution: `ldconsole.exe modify --name MyPhone --resolution 1080,1920,480`
- Start: `ldconsole.exe launch --name MyPhone`
- Stop: `ldconsole.exe quit --name MyPhone`
