from dataclasses import replace
from pathlib import Path
import subprocess
import os

from app.cli.menu import MainMenu
from app.core.config import load_config
from app.core.env import load_env_file, upsert_env
from app.core.logging_config import setup_logging
from app.features.emulator.manager import DeviceManager
from app.jobs.service import JobService
from app.features.proxy.service import ProxyManager
from app.adb.client import ADBClient
from app.features.emulator.ldplayer import LDPlayerBackend


def build_cli():
    load_env_file()
    config = load_config()
    logger = setup_logging(config.logging)

    adb_client, config = _ensure_adb(config, logger.getChild("adb"))
    if adb_client is None:
        return None

    try:
        ld_backend = LDPlayerBackend(adb_client, config.ldplayer, logger.getChild("ldplayer"))
    except FileNotFoundError as exc:
        print(f"[LDPlayer] {exc}")
        logger.error(exc)
        return None

    template_name = os.getenv("LDPLAYER_TEMPLATE", "LDPlayer_template")
    if not _ensure_template_exists(ld_backend, template_name, logger.getChild("template")):
        print("Template setup failed; cannot continue.")
        return None

    instances = list(ld_backend.list_instances())

    config = _ensure_default_instance(config, instances)

    device_manager = DeviceManager({"ldplayer": ld_backend}, logger.getChild("devices"))
    from app.features.proxy import ProxyPool

    proxy_pool = ProxyPool()
    proxy_manager = ProxyManager(proxy_pool, logger.getChild("proxy"))
    job_service = JobService(logger.getChild("jobs"))

    _print_ready_message(config)

    return MainMenu(
        device_manager=device_manager,
        proxy_manager=proxy_manager,
        job_service=job_service,
        logger=logger.getChild("cli"),
        config=config,
        template_name=template_name,
    )


def _handle_no_instances(ld_backend, logger) -> bool:
    print("No LDPlayer instances detected.")
    choice = input("Create a new instance automatically? [Y/n]: ").strip().lower() or "y"
    if choice.startswith("y"):
        name = input("Instance name [LDPlayer]: ").strip() or "LDPlayer"
        created = ld_backend.create_instance(name, resolution=(1080, 1920, 480))
        if created:
            print(f"Created instance '{name}' with 1080x1920 (dpi 480). Starting it once so you can enable ADB...")
            started = ld_backend.start(name)
            if started:
                _print_first_run_steps()
                input("Press Enter after you finish steps 1-4 and close the emulator window...")
                ld_backend.stop(name)
                print("Stopped. Now rerun python main.py and pick option 10.")
            else:
                print("Failed to start instance automatically.")
                _print_first_run_steps()
                print("After completing the steps, rerun python main.py and pick option 10.")
        else:
            print("Failed to create instance automatically. Please use LDPlayer Multi-Instance to create one, enable ADB, then rerun python main.py.")
    else:
        print("Open LDPlayer Multi-Instance, create an instance, enable ADB inside Android settings, then rerun python main.py.")
    _maybe_launch_ldmultiplayer(logger)
    return False


def _print_ready_message(config):
    print("\nSetup complete.")
    print("Tip: Use option 7 to set up the LDPlayer template (first time).")
    print("Tip: Use option 8 to launch and verify ADB connectivity for a runtime instance.")


def _print_first_run_steps():
    print("\nFirst-time setup steps (once per new instance):")
    print(" 1) In the LDPlayer window, open Settings -> Other settings.")
    print(" 2) Set ADB debugging to 'Open local connection'.")
    print(" 3) Enable Root permission.")
    print(" 4) Save settings, then close/restart the emulator.")
    print(" 5) Rerun 'python main.py' and choose option 8 (Test LDPlayer for ADB).")


def _maybe_launch_ldmultiplayer(logger):
    candidates = [
        Path(r"C:\LDPlayer\ldmultiplayer.exe"),
        Path(r"C:\LDPlayer\LDPlayer9\ldmultiplayer.exe"),
        Path(r"C:\LDPlayer\LDPlayer9\ldmutiplayer.exe"),  # some installs use this name
        Path(r"C:\Program Files\LDPlayer\ldmultiplayer.exe"),
        Path(r"C:\Program Files\LDPlayer\LDPlayer9\ldmultiplayer.exe"),
    ]
    for path in candidates:
        if path.exists():
            try:
                subprocess.Popen([str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                print(f"Opened LDPlayer Multi-Instance: {path}")
                logger.info("Launched ldmultiplayer at %s", path)
                return
            except Exception as exc:
                logger.warning("Failed to launch ldmultiplayer: %s", exc)
                return
    print("Could not find ldmultiplayer.exe. Please open LDPlayer Multi-Instance manually to create an instance.")


def _ensure_template_exists(ld_backend, template_name: str, logger) -> bool:
    """Ensure the template instance exists; if not, create and guide user to enable ADB/root."""
    instances = list(ld_backend.list_instances())
    if any(inst.name == template_name for inst in instances):
        logger.info("Template '%s' already exists.", template_name)
        return True

    print(f"Template instance '{template_name}' not found. Creating it now...")
    created = ld_backend.create_instance(template_name, resolution=(1080, 1920, 480))
    if not created:
        print("Failed to create template instance.")
        logger.error("Template creation failed.")
        return False

    print("\nTemplate created. It must be prepared once:")
    print(" 1) LDPlayer window will open.")
    print(" 2) In Android Settings -> Other settings: enable ADB (Open local connection).")
    print(" 3) Enable Root permission.")
    print(" 4) Confirm resolution if needed (already set to 1080x1920 dpi 480).")
    print(" 5) Close the emulator after saving.")
    print("Press Enter to launch the template now and configure it...")
    input()
    ld_backend.launch_no_adb(template_name, timeout=60)
    _print_first_run_steps()
    input("Press Enter after you finish enabling ADB/root and close the emulator window...")
    ld_backend.stop(template_name)
    print("Template setup complete.")
    try:
        upsert_env({"LDPLAYER_TEMPLATE": template_name})
    except Exception:
        pass
    return True


def _ensure_adb(config, logger):
    try:
        client = ADBClient(config.adb, logger)
        return client, config
    except FileNotFoundError as exc:
        print("[ADB] Not found. Paste full path to adb.exe (platform-tools) or press Enter to exit.")
        logger.error(exc)
        path = input("adb.exe path: ").strip()
        if not path:
            print("Exiting. Install Android platform-tools and rerun.")
            return None, config
        new_adb = replace(config.adb, executable=path)
        new_config = replace(config, adb=new_adb)
        try:
            client = ADBClient(new_config.adb, logger)
            return client, new_config
        except FileNotFoundError as exc2:
            logger.error(exc2)
            print("Still cannot find adb. Exiting.")
            return None, config


def _ensure_default_instance(config, instances):
    template_name = os.getenv("LDPLAYER_TEMPLATE", "LDPlayer_template")
    names = [inst.name for inst in instances if inst.name != template_name]

    if config.ldplayer.default_instance == template_name:
        print("Default instance currently points to the template; leaving default unset to protect template.")
        config = replace(config, ldplayer=replace(config.ldplayer, default_instance=""))

    if config.ldplayer.default_instance in names and config.ldplayer.default_instance:
        return config
    if not names:
        return config
    print("Available LDPlayer instances:")
    for n in names:
        print(f"- {n}")
    chosen = input(f"Choose default instance [{names[0]}]: ").strip() or names[0]
    new_ld = replace(config.ldplayer, default_instance=chosen)
    new_config = replace(config, ldplayer=new_ld)
    return new_config


def main():
    menu = build_cli()
    if not menu:
        return
    menu.run()


if __name__ == "__main__":
    main()
