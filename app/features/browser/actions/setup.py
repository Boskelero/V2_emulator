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

    if _onboarding_ready_for_exit(adb, serial, logger, cfg, attempts=1):
        print("Onboarding already complete; exiting setup.")
        if logger:
            logger.info("Onboarding already complete; exiting setup early")
        return _finish_setup(adb, serial, cfg, logger)

    tap_steps = [
        ("Use without an account", cfg.first_run_tap),
        ("More", cfg.more_button_tap),
        ("Turn it on", cfg.turn_it_on_tap),
        ("More (second)", cfg.more_button_tap),
        ("Approval", cfg.approval_button_tap),
    ]
    for idx, (label, (x, y)) in enumerate(tap_steps, start=3):
        if _onboarding_ready_for_exit(adb, serial, logger, cfg, attempts=1):
            print("Onboarding detected before next tap; stopping tap sequence.")
            if logger:
                logger.info("Onboarding ready before tap '%s'; exiting setup", label)
            return _finish_setup(adb, serial, cfg, logger)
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
        if _onboarding_ready_for_exit(adb, serial, logger, cfg, attempts=1):
            print(f"Onboarding completed after '{label}'; stopping further taps.")
            if logger:
                logger.info("Onboarding completed after tap '%s'; exiting setup", label)
            return _finish_setup(adb, serial, cfg, logger)

    # Post-sequence confirmation window (no taps)
    state = _confirm_onboarding_exit(adb, serial, logger, cfg)
    print(f"Post-sequence onboarding state: {state}")
    if logger:
        logger.info("Post-sequence onboarding state: %s", state)
    if state == "normal":
        return _finish_setup(adb, serial, cfg, logger)

    if state != "visible":
        print("Onboarding state uncertain after confirmation; not retrying taps.")
        if logger:
            logger.info("Onboarding state uncertain after confirmation; skipping retries")
        return False

    _, retry_marker = _detect_onboarding_state(adb, serial, logger, return_marker=True)
    retry_start = _retry_start_index(retry_marker)
    print(f"Onboarding still visible after confirmation; retrying from '{tap_steps[retry_start][0]}'")
    if logger:
        logger.info(
            "Retrying onboarding from step '%s' marker=%s", tap_steps[retry_start][0], retry_marker
        )
    for idx, (label, (x, y)) in enumerate(tap_steps[retry_start:], start=3 + retry_start):
        if _onboarding_ready_for_exit(adb, serial, logger, cfg, attempts=1):
            print("Onboarding detected before retry tap; stopping.")
            if logger:
                logger.info("Onboarding ready before retry tap '%s'; exiting setup", label)
                return _finish_setup(adb, serial, cfg, logger)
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
        if _onboarding_ready_for_exit(adb, serial, logger, cfg, attempts=1):
            print(f"Onboarding completed after retry tap '{label}'.")
            if logger:
                logger.info("Onboarding completed after retry tap '%s'; exiting setup", label)
            return _finish_setup(adb, serial, cfg, logger)
    state = _detect_onboarding_state(adb, serial, logger)
    print(f"Post-retry onboarding state: {state}")
    if logger:
        logger.info("Post-retry onboarding state: %s", state)
    if state != "normal":
        print("Browser setup did not reach normal UI after retry.")
        return False

    return _finish_setup(adb, serial, cfg, logger)


def _progress(step: int, total: int, msg: str) -> None:
    print(f"[{step}/{total}] {msg}")


def _finish_setup(adb, serial: str, cfg: BrowserConfig, logger) -> bool:
    nav_ok = _navigate_to_google(adb, serial, cfg, logger)
    if not nav_ok:
        print("Browser setup completed but google.com not confirmed.")
        return False

    consent_ok = _handle_google_consent(adb, serial, cfg, logger)
    if consent_ok:
        print("First time Setup done 100%")
        return True

    print("Google consent handling failed; setup incomplete.")
    return False


def _navigate_to_google(adb, serial: str, cfg: BrowserConfig, logger) -> bool:
    try:
        print("Navigating to google.com via intent...")
        intent_cmd = (
            f'am start -a android.intent.action.VIEW -d https://google.com '
            f'{cfg.browser_package}/{cfg.launch_activity}'
        )
        adb.shell(intent_cmd, device=serial, timeout=6.0, return_proc=True)
        time.sleep(3.0)
        if _confirm_google_loaded(adb, serial, logger):
            print("Google page loaded (intent).")
            if logger:
                logger.info("google.com confirmed loaded via intent after setup")
            return True
        print("Intent navigation not confirmed; using tap/type fallback...")

        x, y = cfg.address_bar_tap
        print(f"Tapping search field at {x},{y}")
        _tap_no_log(adb, serial, x, y)
        time.sleep(0.6)
        print("Typing URL...")
        adb.shell('input text "google.com"', device=serial, timeout=4.0)
        time.sleep(0.3)
        print("Pressing Enter...")
        adb.shell("input keyevent 66", device=serial, timeout=3.0)
        time.sleep(3.0)
        if _confirm_google_loaded(adb, serial, logger):
            print("Google page loaded (fallback).")
            if logger:
                logger.info("google.com confirmed loaded via fallback after setup")
            return True

        print("google.com not confirmed after intent and fallback.")
        if logger:
            logger.warning("google.com not confirmed after intent and fallback")
        return False
    except Exception as exc:
        print(f"Navigation to google.com failed: {exc}")
        if logger:
            logger.error("Navigation to google.com failed: %s", exc)
        return False


def _confirm_google_loaded(adb, serial: str, logger) -> bool:
    try:
        adb.shell("uiautomator dump /sdcard/browser_nav.xml", device=serial, timeout=6.0)
        xml = adb.shell("cat /sdcard/browser_nav.xml", device=serial, timeout=4.0) or ""
    except Exception as exc:
        if logger:
            logger.debug("google.com confirmation dump failed: %s", exc)
        return False
    lower = xml.lower()
    url_markers = ["https://www.google.com", "http://www.google.com", "google.com/", "google.com"]
    consent_base = ["before you continue to google"]
    consent_actions = ["accept all", "reject all", "more options", "read more"]

    url_hit = any(m in lower for m in url_markers)
    consent_hit = any(b in lower for b in consent_base) and any(a in lower for a in consent_actions)

    if url_hit:
        if logger:
            logger.info("google.com confirmed via URL marker")
        return True
    if consent_hit:
        if logger:
            logger.info("google.com confirmed via consent screen marker")
        return True
    return False


def _handle_google_consent(adb, serial: str, cfg: BrowserConfig, logger) -> bool:
    try:
        print("Handling Google consent popup...")
        rx, ry = cfg.google_read_more_tap
        ax, ay = cfg.google_accept_all_tap

        print("Tapped Read more (1/2)")
        if not _tap_strict(adb, serial, rx, ry, logger, "Read more (1/2)"):
            return False
        time.sleep(2.0)

        print("Tapped Read more (2/2)")
        if not _tap_strict(adb, serial, rx, ry, logger, "Read more (2/2)"):
            return False
        time.sleep(0.8)

        print("Tapped Accept all")
        if not _tap_strict(adb, serial, ax, ay, logger, "Accept all"):
            return False
        time.sleep(1.0)
        return True
    except Exception as exc:
        print(f"Consent handling failed: {exc}")
        if logger:
            logger.error("Consent handling failed: %s", exc)
        return False


def _tap_no_log(adb, serial: str, x: int, y: int):
    try:
        adb.shell(f"input tap {x} {y}", device=serial, timeout=5.0, return_proc=True)
    except Exception:
        pass


def _tap_strict(adb, serial: str, x: int, y: int, logger, label: str) -> bool:
    try:
        result = adb.shell(f"input tap {x} {y}", device=serial, timeout=5.0, return_proc=True)
        if result.returncode != 0:
            print(f"{label} tap failed (rc={result.returncode})")
            if logger:
                logger.error("%s tap failed rc=%s stdout=%s stderr=%s", label, result.returncode, result.stdout.strip(), result.stderr.strip())
            return False
        if logger:
            logger.info("%s at %s,%s rc=%s stdout=%s stderr=%s", label, x, y, result.returncode, result.stdout.strip(), result.stderr.strip())
        return True
    except Exception as exc:
        print(f"{label} tap failed: {exc}")
        if logger:
            logger.error("%s tap failed: %s", label, exc)
        return False


def _confirm_onboarding_exit(adb, serial: str, logger, cfg: BrowserConfig, attempts: int = 3) -> str:
    """
    Short, no-tap confirmation window to allow Chrome to transition to normal UI.
    Returns the last observed state ('normal', 'visible', or 'unknown').
    """
    pause = min(2.0, max(0.5, cfg.step_pause_seconds / 2))
    last_state = "unknown"

    for attempt in range(1, attempts + 1):
        state = _detect_onboarding_state(adb, serial, logger)
        last_state = state
        print(f"Post-sequence confirmation state: {state} (attempt {attempt}/{attempts})")
        if logger:
            logger.info("Post-sequence confirmation state %s (attempt %s/%s)", state, attempt, attempts)
        if state == "normal":
            return "normal"
        if attempt < attempts:
            time.sleep(pause)
    return last_state


def _retry_start_index(marker: str | None) -> int:
    """
    Map detected onboarding marker to the most likely next tap step.
    Defaults to the first step when unsure.
    """
    if not marker:
        return 0
    marker = marker.lower()
    if "turn it on" in marker or "turn on sync" in marker:
        return 2
    if "more options" in marker or "more" in marker:
        return 1
    # welcome/accept/use without account and unknown fall back to first step
    return 0


def _onboarding_ready_for_exit(adb, serial: str, logger, cfg: BrowserConfig, attempts: int | None = None) -> bool:
    """
    Lightweight onboarding state with retries:
      - visible: onboarding markers found -> not ready
      - normal: chrome-specific normal markers found -> ready
      - unknown: retry a few times before deciding
    """
    attempts = attempts or 3
    pause = cfg.step_pause_seconds
    single_check = attempts == 1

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
        if single_check:
            print("Onboarding state: UI not ready yet (single check).")
            if logger:
                logger.info("Onboarding state unknown (single check)")
            break
        print(f"Onboarding state: UI not ready yet, retrying... (attempt {attempt}/{attempts})")
        if logger:
            logger.info("Onboarding state unknown (attempt %s/%s)", attempt, attempts)
        time.sleep(pause)

    # After retries, treat unknown as not ready to avoid false early exit
    if single_check:
        print("Onboarding state still unknown after single check; continuing taps.")
        if logger:
            logger.info("Onboarding state unknown after single check; continuing taps")
    else:
        print("Onboarding state still unknown after retries; continuing taps.")
        if logger:
            logger.info("Onboarding state unknown after retries; continuing taps")
    return False


def _detect_onboarding_state(adb, serial: str, logger=None, return_marker: bool = False):
    """
    Returns one of: 'visible', 'normal', 'unknown'.
    If return_marker=True, also returns the first matched marker string (or None).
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
        return ("unknown", None) if return_marker else "unknown"
    except Exception as exc:
        if logger:
            logger.debug("Onboarding check failed; continuing taps: %s", exc)
        return ("unknown", None) if return_marker else "unknown"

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
        "articles for you",
        "discover",
    ]

    onboarding_hits = [m for m in onboarding_markers if m in lower]
    normal_hits = [m for m in normal_markers if m in lower]

    if logger:
        logger.debug(
            "Onboarding detect markers: onboarding=%s normal=%s",
            onboarding_hits,
            normal_hits,
        )

    if normal_hits:
        state = "normal"
        matched_marker = normal_hits[0]
    elif onboarding_hits:
        state = "visible"
        matched_marker = onboarding_hits[0]
    else:
        state = "unknown"
        matched_marker = None

    if return_marker:
        return state, matched_marker
    return state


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
