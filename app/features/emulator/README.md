# Emulator Feature Notes

## LDPlayer backend (what it does)
- Resolves ldconsole.exe automatically.
- Can create an instance (ldconsole add) with phone-like resolution 1080x1920 dpi 480.
- Can start/stop instances and waits for ADB device to appear.
- Parses `list2` to report running/stopped state.

## First-time flow (CLI)
1) Run `python main.py`.
2) If no instances, accept auto-create. The app sets resolution and starts it once.
3) Inside emulator: Settings ? Other settings (or Developer Options) ? ADB debugging ? Open local connection.
4) Close emulator, rerun `python main.py`; pick the detected instance (saved to .env).
5) Use menu option 10 to start/stop + verify ADB.

## Manual ldconsole commands (for reference)
- List: `ldconsole.exe list2`
- Create: `ldconsole.exe add --name MyPhone`
- Set resolution: `ldconsole.exe modify --name MyPhone --resolution 1080,1920,480`
- Start: `ldconsole.exe launch --name MyPhone`
- Stop: `ldconsole.exe quit --name MyPhone`

## ADB
- The app auto-resolves adb; if missing, it prompts once and saves ADB_PATH to .env.
- You can pre-set `ADB_PATH` in .env to skip the prompt.

## Defaults
- Instance default resolution on auto-create: 1080x1920 dpi 480.
- Default instance name if not provided: `LDPlayer`.
