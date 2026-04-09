from __future__ import annotations

import time

from subprocess import TimeoutExpired

from app.features.browser.config import BrowserConfig, load_browser_config


def browser_setup(*, adb, serial: str | None, logger=None, config: BrowserConfig | None = None) -> bool:
    """
    First-time browser entry:
      1) launch Chrome
      2) verify Chrome package (fast, non-blocking)
      3) dismiss onboarding via fixed taps
    """
    cfg = config or load_browser_config()
    if not adb or not serial:
        print("No ADB device available; cannot run browser setup.")
        return False

    print(f"Starting browser setup flow on serial '{serial}'...")
    if logger:
        logger.info("Browser setup starting on serial=%s", serial)

    total_steps = 1 + 1 + 5  # launch, package check, 5 taps

    # Pre-flight readiness
    ready_ok, ready_reason = _device_ready(adb, serial, logger)
    if not ready_ok:
        print(f"Device not ready: {ready_reason}. Aborting browser setup.")
        return False

    # 1) Launch Chrome
    _progress(1, total_steps, "Launching Chrome")
    try:
        start = time.time()
        print("Launching Chrome via am start ...")
        result = adb.shell(
            f"am start -n {cfg.browser_package}/{cfg.launch_activity}",
            device=serial,
            timeout=8.0,
            return_proc=True,
        )
        elapsed = time.time() - start
        print(f"Chrome launch command returned in {elapsed:.2f}s (rc={result.returncode})")
        if logger:
            logger.info(
                "Chrome launch cmd rc=%s duration=%.2fs stdout=%s stderr=%s",
                result.returncode,
                elapsed,
                result.stdout.strip(),
                result.stderr.strip(),
            )
        print("Waiting for Chrome UI to appear...")
        time.sleep(cfg.launch_wait_seconds)
    except TimeoutExpired as exc:
        msg = f"Chrome launch timed out after {exc.timeout}s: {exc.cmd}"
        if logger:
            logger.error(msg)
        print(msg)
        return False
    except Exception as exc:
        if logger:
            logger.error("Failed to launch Chrome: %s", exc)
        print(f"Failed to launch Chrome: {exc}")
        return False

    # 2) Fast package check (non-blocking feel)
    _progress(2, total_steps, "Checking Chrome install")
    try:
        start = time.time()
        print("Running package check (pm list packages)...")
        result = adb.shell(
            f"pm list packages {cfg.browser_package}",
            device=serial,
            timeout=6.0,
            return_proc=True,
        )
        out = result.stdout
        elapsed = time.time() - start
        print(f"Package check finished in {elapsed:.2f}s (rc={result.returncode})")
        if logger:
            logger.info(
                "Package check rc=%s duration=%.2fs stdout=%s stderr=%s",
                result.returncode,
                elapsed,
                result.stdout.strip(),
                result.stderr.strip(),
            )
    except Exception as exc:
        if logger:
            logger.warning("Package check skipped/failed: %s", exc)
        print(f"Package check skipped/failed: {exc}")

    # 3) Deterministic onboarding taps
    print("Waiting for Chrome UI settle before taps...")
    time.sleep(cfg.launch_wait_seconds)

    tap_steps = [
        ("Use without an account", cfg.first_run_tap),
        ("More", cfg.more_button_tap),
        ("Turn it on", cfg.turn_it_on_tap),
        ("More (second)", cfg.more_button_tap),
        ("Approval", cfg.approval_button_tap),
    ]
    for idx, (label, (x, y)) in enumerate(tap_steps, start=3):
        _progress(idx, total_steps + 1, f"Tapping '{label}'")
        try:
            print(f"About to tap '{label}' at {x},{y} ...")
            start = time.time()
            result = adb.shell(f"input tap {x} {y}", device=serial, timeout=5.0, return_proc=True)
            elapsed = time.time() - start
            msg = f"Tapped '{label}' at {x},{y} ({elapsed:.2f}s rc={result.returncode})"
            print(msg)
            if logger:
                logger.info(
                    "%s stdout=%s stderr=%s",
                    msg,
                    result.stdout.strip(),
                    result.stderr.strip(),
                )
        except TimeoutExpired as exc:
            msg = f"Tap '{label}' timed out after {exc.timeout}s: {exc.cmd}"
            if logger:
                logger.error(msg)
            print(msg)
            return False
        except Exception as exc:
            if logger:
                logger.error("Tap failed (%s): %s", label, exc)
            print(f"Tap failed ({label}): {exc}")
            return False
        time.sleep(cfg.step_pause_seconds)

    # Single post-sequence validation
    state = _detect_onboarding_state(adb, serial, logger)
    print(f"Post-sequence onboarding state: {state}")
    if logger:
        logger.info("Post-sequence onboarding state: %s", state)
    if state != "normal":
        print("Onboarding not confirmed; retrying full tap sequence once.")
        for idx, (label, (x, y)) in enumerate(tap_steps, start=3):
            _progress(idx, total_steps + 1, f"Retry tap '{label}'")
            try:
                print(f"[Retry] Tapping '{label}' at {x},{y} ...")
                result = adb.shell(f"input tap {x} {y}", device=serial, timeout=5.0, return_proc=True)
                print(f"[Retry] rc={result.returncode}")
            except Exception as exc:
                print(f"[Retry] Tap failed ({label}): {exc}")
                if logger:
                    logger.error("[Retry] Tap failed (%s): %s", label, exc)
                return False
            time.sleep(cfg.step_pause_seconds)
        state = _detect_onboarding_state(adb, serial, logger)
        print(f"Post-retry onboarding state: {state}")
        if logger:
            logger.info("Post-retry onboarding state: %s", state)
        if state != "normal":
            print("Browser setup did not reach normal UI after retry.")
            return False

    print("Browser setup completed.")
    return True


def _progress(step: int, total: int, msg: str) -> None:
    print(f"[{step}/{total}] {msg}")


def _onboarding_ready_for_exit(adb, serial: str, logger, cfg: BrowserConfig) -> bool:
    """
    Lightweight onboarding state with retries:
      - visible: onboarding markers found -> not ready
      - normal: chrome-specific normal markers found -> ready
      - unknown: retry a few times before deciding
    """
    attempts = 3
    pause = cfg.step_pause_seconds

    for attempt in range(1, attempts + 1):
        state = _detect_onboarding_state(adb, serial, logger)
        if state == "visible":
            print(f"Onboarding state: visible (attempt {attempt}/{attempts})")
            if logger:
                logger.info("Onboarding state visible (attempt %s/%s)", attempt, attempts)
            return False
        if state == "normal":
            print(f"Onboarding state: normal browser UI detected (attempt {attempt}/{attempts})")
            if logger:
                logger.info("Onboarding state normal (attempt %s/%s)", attempt, attempts)
            return True
        # unknown
        print(f"Onboarding state: UI not ready yet, retrying... (attempt {attempt}/{attempts})")
        if logger:
            logger.info("Onboarding state unknown (attempt %s/%s)", attempt, attempts)
        time.sleep(pause)

    # After retries, treat unknown as not ready to avoid false early exit
    print("Onboarding state still unknown after retries; continuing taps.")
    if logger:
        logger.info("Onboarding state unknown after retries; continuing taps")
    return False


def _detect_onboarding_state(adb, serial: str, logger=None) -> str:
    """
    Returns one of: 'visible', 'normal', 'unknown'.
    """
    try:
        print("Running onboarding check (uiautomator dump)...")
        start = time.time()
        adb.shell("uiautomator dump /sdcard/browser_setup.xml", device=serial, timeout=6.0)
        dump_elapsed = time.time() - start
        print(f"uiautomator dump finished in {dump_elapsed:.2f}s")

        start = time.time()
        xml = adb.shell("cat /sdcard/browser_setup.xml", device=serial, timeout=4.0) or ""
        cat_elapsed = time.time() - start
        print(f"uiautomator read finished in {cat_elapsed:.2f}s")
    except TimeoutExpired as exc:
        if logger:
            logger.debug("Onboarding check timed out: %s", exc)
        print(f"Onboarding check timed out after {exc.timeout}s")
        return "unknown"
    except Exception as exc:
        if logger:
            logger.debug("Onboarding check failed; continuing taps: %s", exc)
        return "unknown"

    lower = xml.lower()

    onboarding_markers = [
        "use without an account",
        "turn it on",
        "turn on sync",
        "more options",
        "accept & continue",
        "welcome to chrome",
    ]
    normal_markers = [
        "search or type web address",
        "new tab",
        "incognito",
        "bookmarks",
        "chrome://",
    ]

    if any(marker in lower for marker in onboarding_markers):
        return "visible"
    if any(marker in lower for marker in normal_markers):
        return "normal"
    return "unknown"


def _device_ready(adb, serial: str, logger=None) -> tuple[bool, str]:
    """
    Quick readiness check before attempting Chrome launch.
    """
    try:
        start = time.time()
        out = adb.shell("getprop sys.boot_completed", device=serial, timeout=4.0)
        elapsed = time.time() - start
        print(f"Boot flag check finished in {elapsed:.2f}s -> '{out.strip()}'")
        if logger:
            logger.info("Boot flag check serial=%s value=%s duration=%.2fs", serial, out.strip(), elapsed)
        if "1" not in out:
            return False, "sys.boot_completed not reported"
    except Exception as exc:
        if logger:
            logger.info("Boot flag check failed: %s", exc)
        return False, f"boot flag check failed: {exc}"

    try:
        start = time.time()
        ping = adb.shell("echo ping", device=serial, timeout=3.0)
        elapsed = time.time() - start
        print(f"Echo check finished in {elapsed:.2f}s -> '{ping.strip()}'")
        if logger:
            logger.info("Echo check serial=%s value=%s duration=%.2fs", serial, ping.strip(), elapsed)
    except Exception as exc:
        return False, f"echo check failed: {exc}"

    return True, "ready"


def browser_launch_diagnostic(*, adb, serial: str | None, logger=None, config: BrowserConfig | None = None) -> bool:
    """
    Isolated Chrome launch test: checks package presence, runs am start once, reports outputs.
    """
    cfg = config or load_browser_config()
    if not adb or not serial:
        print("No ADB device; cannot run launch diagnostic.")
        return False

    print("== Chrome Launch Diagnostic ==")

    # Package check
    try:
        start = time.time()
        print("Checking package presence...")
        result = adb.shell(
            f"pm list packages {cfg.browser_package}",
            device=serial,
            timeout=6.0,
            return_proc=True,
        )
        elapsed = time.time() - start
        print(f"Package check rc={result.returncode} in {elapsed:.2f}s")
        print(f"stdout: {result.stdout.strip()}")
        print(f"stderr: {result.stderr.strip()}")
    except Exception as exc:
        print(f"Package check failed: {exc}")

    # Launch attempt
    try:
        start = time.time()
        print("Launching Chrome via am start ...")
        result = adb.shell(
            f"am start -n {cfg.browser_package}/{cfg.launch_activity}",
            device=serial,
            timeout=8.0,
            return_proc=True,
        )
        elapsed = time.time() - start
        print(f"Launch rc={result.returncode} in {elapsed:.2f}s")
        print(f"stdout: {result.stdout.strip()}")
        print(f"stderr: {result.stderr.strip()}")
        return result.returncode == 0
    except TimeoutExpired as exc:
        print(f"Launch timed out after {exc.timeout}s: {exc.cmd}")
        return False
    except Exception as exc:
        print(f"Launch failed: {exc}")
        return False
