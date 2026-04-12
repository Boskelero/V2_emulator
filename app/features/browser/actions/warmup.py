from __future__ import annotations

import random
import time

from app.features.browser.config import BrowserConfig, load_browser_config
from app.features.browser.actions.search import browser_search
from app.features.browser.actions.visit import browser_visit
from app.features.browser.actions.state_store import (
    is_browser_configured,
    record_browser_warmup_run,
)


def browser_warmup(
    *,
    adb,
    serial: str | None,
    logger=None,
    config: BrowserConfig | None = None,
    emulator_name: str | None = None,
) -> bool:
    cfg = config or load_browser_config()
    if not adb or not serial:
        print("No ADB device available; cannot run browser warmup.")
        return False

    emu_name = (emulator_name or serial or "default_emulator").strip() or "default_emulator"
    if not is_browser_configured(emu_name, logger=logger):
        print("Browser first-time setup is not complete. Run option 1 first.")
        if logger:
            logger.warning("Warmup blocked: browser.configured is false emulator=%s", emu_name)
        return False

    budget_seconds = random.randint(180, 360)
    start_ts = time.time()
    succeeded_actions = 0
    attempted_actions = 0
    action_queue = _build_action_queue()

    print(f"Starting browser warmup for '{emu_name}' with target {budget_seconds}s...")
    if logger:
        logger.info("Browser warmup start emulator=%s budget=%ss", emu_name, budget_seconds)

    while True:
        elapsed = time.time() - start_ts
        remaining = budget_seconds - elapsed
        if remaining <= 0:
            break

        if attempted_actions > 0 and remaining < 12:
            if logger:
                logger.info("Warmup stopping due to short remaining time: %.2fs", remaining)
            break

        if not action_queue:
            action_queue = _build_action_queue(extra=True)

        action_name = action_queue.pop(0)
        attempted_actions += 1
        print(
            f"Warmup action {attempted_actions}: {action_name} "
            f"(elapsed={int(elapsed)}s remaining={int(max(0, remaining))}s)"
        )

        ok = False
        try:
            if action_name == "search":
                ok = browser_search(adb=adb, serial=serial, logger=logger, config=cfg)
            else:
                ok = browser_visit(None, adb=adb, serial=serial, logger=logger, config=cfg)
        except Exception as exc:
            print(f"Warmup action '{action_name}' failed: {exc}")
            if logger:
                logger.warning("Warmup action failed action=%s error=%s", action_name, exc)
            ok = False

        if ok:
            succeeded_actions += 1

        post_pause = random.uniform(2.0, 7.0)
        remaining = budget_seconds - (time.time() - start_ts)
        if remaining > 0:
            pause_now = min(post_pause, remaining)
            print(f"Warmup pause: {pause_now:.1f}s")
            time.sleep(pause_now)

    elapsed_total = int(max(0, time.time() - start_ts))
    meaningful_min_seconds = max(90, int(budget_seconds * 0.45))
    warmed_up = succeeded_actions >= 2 and elapsed_total >= meaningful_min_seconds

    record_browser_warmup_run(
        emu_name,
        run_seconds=elapsed_total,
        succeeded_actions=succeeded_actions,
        warmed_up=warmed_up,
        logger=logger,
    )

    print(
        "Browser warmup finished: "
        f"attempted={attempted_actions} succeeded={succeeded_actions} "
        f"elapsed={elapsed_total}s warmed_up={warmed_up}"
    )
    if logger:
        logger.info(
            "Browser warmup finished emulator=%s attempted=%s succeeded=%s elapsed=%ss warmed_up=%s",
            emu_name,
            attempted_actions,
            succeeded_actions,
            elapsed_total,
            warmed_up,
        )
    return warmed_up


def _build_action_queue(extra: bool = False) -> list[str]:
    if extra:
        searches = random.randint(1, 2)
        visits = random.randint(1, 2)
    else:
        searches = random.randint(2, 5)
        visits = random.randint(2, 4)
    queue = ["search"] * searches + ["visit"] * visits
    random.shuffle(queue)
    return queue
