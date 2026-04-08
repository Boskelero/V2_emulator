from __future__ import annotations

from pathlib import Path


class EmulatorMenu:
    def __init__(self, parent_menu):
        self.parent = parent_menu

    def show(self):
        while True:
            print("\n=== LDPlayer Tools ===")
            print("1) Show instances / start / stop")
            print("2) Setup LDPlayer template (first-time setup)")
            print("3) Create runtime from template + test ADB")
            print("4) Hard reset runtime (clone from template)")
            print("q) Back")
            choice = input("Select: ").strip().lower()
            if choice == "1":
                self.emulator_manager_menu()
            elif choice == "2":
                self.setup_ldplayer_template()
            elif choice == "3":
                self.test_ldplayer()
            elif choice == "4":
                self.test_ldplayer_hard_reset()
            elif choice in {"q", "quit", "back"}:
                return
            else:
                print("Invalid selection.")

    # Actions -------------------------------------------------------------
    def emulator_manager_menu(self):
        backends = self.parent.device_manager.list_backends()
        if not backends:
            print("No device backends registered.")
            return
        print(f"Available backends: {', '.join(backends)}")
        target = input(f"Select backend [{backends[0]}]: ").strip() or backends[0]
        instances = self.parent.device_manager.list_instances(target)
        if instances:
            print(f"{target} instances:")
            for inst in instances:
                print(f"- {inst.name} ({inst.state})")
        else:
            print(f"No instances found for backend '{target}'.")
        action = input("Start (s) / Stop (x) an instance? [Enter to skip]: ").strip().lower()
        if action in {"s", "x"}:
            name = input("Instance name: ").strip()
            if not name:
                print("No instance name provided.")
                return
            if action == "s":
                ok = self.parent.device_manager.start_instance(target, name)
                print("Start result:", "ok" if ok else "failed")
            else:
                ok = self.parent.device_manager.stop_instance(target, name)
                print("Stop result:", "ok" if ok else "failed")

    def setup_ldplayer_template(self):
        backend = self.parent.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return False
        if any(inst.name == self.parent.template_name for inst in backend.list_instances()):
            print(f"Template '{self.parent.template_name}' already exists. Keep it read-only.")
            return True

        print(f"Creating template instance '{self.parent.template_name}' ...")
        created = backend.create_instance(self.parent.template_name, resolution=(1080, 1920, 480))
        if not created:
            print("Template creation failed.")
            return False

        print("\nTemplate created. Configure it once:")
        _print_adb_enable_steps()
        print("Template will launch now so you can enable settings inside Android...")
        backend.launch_no_adb(self.parent.template_name, timeout=60)
        input("Press Enter after enabling ADB/local connection, enabling root, and closing the emulator window...")
        backend.stop(self.parent.template_name)
        print("Template setup done. It will be used for future clones.")
        try:
            from app.core.env import upsert_env
            upsert_env({"LDPLAYER_TEMPLATE": self.parent.template_name})
        except Exception:
            pass
        return True

    def test_ldplayer(self):
        backend = self.parent.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return False

        # Clone a fresh runtime from the template and test ADB
        print(f"Cloning runtime from template '{self.parent.template_name}' ...")
        ok, info = backend.hard_reset_instance(
            name=None,
            template_name=self.parent.template_name,
            wait_for_adb=True,
            stop_timeout=10,
        )
        if not ok:
            reason = (info or {}).get("reason") if isinstance(info, dict) else info
            print(f"FAILED: Could not create runtime from template. Reason: {reason or 'unknown'}")
            return False

        runtime_name = info.get("new_instance")
        serial = info.get("serial")

        if serial:
            print(f"SUCCESS: Runtime '{runtime_name}' is running. ADB serial: {serial}")
            return True

        # Fallback: try light launch + adb attach just in case
        print("Runtime created but no ADB serial detected yet; attempting quick ADB attach...")
        running = backend.launch_no_adb(runtime_name, timeout=45)
        backend = self.parent.device_manager.backends.get("ldplayer")
        if not running:
            print("ERROR: Launch failed. Enable ADB local connection in LDPlayer.")
        # Attempt quick ADB connect (non-blocking)
        instances = list(backend.list_instances())
        inst = next((i for i in instances if i.name == runtime_name), None)
        is_running_state = inst is not None and inst.state == "running"
        running = running or is_running_state
        serial = None
        try:
            before = set()
            try:
                before = set(backend.adb.devices())
            except Exception:
                before = set()
            if inst and inst.adb_port:
                # Wait for the port to start listening before giving up.
                serial = backend.wait_for_adb_port(before, inst.adb_port, timeout=90, interval=5)
                if serial:
                    backend.last_started_serial = serial
                    backend.last_started_adb_port = inst.adb_port
            if not serial and inst and inst.adb_port:
                backend._adb_connect_port(inst.adb_port)  # type: ignore[attr-defined]
            if not serial:
                serials = backend.adb.devices()
                serial = serials[0] if serials else None
            if serial:
                backend.last_started_serial = serial
                backend.last_started_adb_port = inst.adb_port if inst else None
        except Exception:
            serial = None
        if not serial:
            _print_adb_enable_steps()
            print("No ADB device; will try ldconsole fallback.")

        if running and serial:
            print(f"SUCCESS: Runtime '{runtime_name}' running; ADB connected: {serial}")
            return True
        elif running:
            print("WARNING: Instance running; ADB not reachable.")
            return False
        else:
            print("ERROR: Instance not running.")
            return False

    def test_ldplayer_hard_reset(self):
        backend = self.parent.device_manager.backends.get("ldplayer")
        if not backend:
            print("LDPlayer backend unavailable.")
            return False

        # Auto-pick a running runtime (non-template) to retire; if none, skip stop/remove.
        insts = [
            inst for inst in backend.list_instances()
            if inst.name.lower() != self.parent.template_name.lower() and inst.state == "running"
        ]
        instance_name = insts[0].name if insts else None
        if instance_name:
            print(f"Auto-selected runtime to retire: {instance_name}")
        else:
            print("No running runtime found; will just create a new one.")

        print(f"Hard resetting (clone from template '{self.parent.template_name}') ...")
        ok, info = backend.hard_reset_instance(instance_name, template_name=self.parent.template_name, remove_old=bool(instance_name))
        if ok:
            new_name = info.get("new_instance")
            serial = info.get("serial")
            tpl = info.get("template")
            print(f"SUCCESS: Cloned from '{tpl}' to '{new_name}'. ADB serial: {serial or 'unknown'}")
            if instance_name:
                print(f"Old runtime '{instance_name}' was stopped/removed (best effort).")
            else:
                print("Old runtime not specified; only new runtime created.")
            return True
        reason = (info or {}).get("reason") if isinstance(info, dict) else info
        tpl = info.get("template") if isinstance(info, dict) else None
        print(f"FAILED: Hard reset error -> {reason or 'unknown'} (old: {instance_name}, template: {tpl or 'n/a'})")
        return False


# Local helper for clear ADB instructions
def _print_adb_enable_steps():
    print("\nEnable ADB in LDPlayer (once per instance):")
    print(" 1) In the LDPlayer window, open Settings -> Other settings.")
    print(" 2) Set ADB debugging to 'Open local connection'.")
    print(" 3) Enable Root permission.")
    print(" 4) Save settings, then close/restart the emulator.")
    print(" 5) Rerun option 10 in this menu.")
