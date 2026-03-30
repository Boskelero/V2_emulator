# TODO (next 4 steps)

1) LDPlayer backend – list/start/stop + ADB readiness checks in app/features/emulator/ldplayer.py; surface via DeviceManager. **Status: DONE (v1)**
2) Proxy import & pool – add CSV/JSON import, validation, and persistence in app/features/proxy/ (extend ProxyPool, ProxyManager). **Status: TODO**
3) Diagnostics – expand app/workflows/diagnostics.py to test adb availability, list devices/instances, and log issues. **Status: TODO**
4) Cycle runner – define minimal job/cycle workflow in app/workflows/cycle_runner.py, including placeholder steps for account selection, proxy assignment, and device allocation. **Status: TODO**

# Onboarding (must be done first)
- Install LDPlayer 9 (default C:\LDPlayer\LDPlayer9\ldconsole.exe).
- Install Android platform-tools (adb); if not on PATH, the app will prompt once and save ADB_PATH to .env.
- Create LDPlayer base instance with ADB enabled (e.g., base_adb_template) using Multi-Instance, enable ADB in Android settings, then shut it down.
- If console path or instance name differ, the app will prompt and save LDPLAYER_INSTANCE to .env.
- First run: python main.py -> follow prompts -> Settings to confirm console path/instance -> Diagnostics to confirm instances.
