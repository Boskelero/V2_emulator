# MyTelegram Split Refactor Plan

## 1) Current Flow (As Implemented Today)

### End-to-end trace
1. `CycleRunner.run_workflow()` in `app/workflows/cycle_runner.py` runs:
   - runtime prep/reset
   - proxy setup
   - Telegram flow via `_run_telegram_flow(...)`
2. On Telegram success (`tg_ok=True`), it immediately calls:
   - `_handle_telegram_success(...)` in `cycle_runner.py`
3. `_handle_telegram_success(...)` immediately launches MyTelegram:
   - `run_proxied_mytelegram_full_flow(...)` from `app/features/my_telegram_local_browser/controller.py`
4. That MyTelegram flow:
   - logs in to `my.telegram.org`
   - opens `/apps`
   - runs `create_or_extract_app_credentials(...)` from `app/features/my_telegram_local_browser/app_creator.py`
5. If MyTelegram is not configured, `_handle_telegram_success(...)` may run debug fallback:
   - `run_proxied_mytelegram_debug_flow(...)`
6. If credentials exist, `_handle_telegram_success(...)` then builds session in same cycle:
   - `build_session(...)` from `app/features/session/controller.py`
7. Account state is saved from inside `_handle_telegram_success(...)`:
   - `MYTG_PENDING`, `MYTG_API_FORM_PENDING`, `SESSION_PENDING`, or `COMPLETE`
8. On full success, account is moved active -> success:
   - `move_account_to_success(...)` in `app/features/fivesim/storage.py`

### Files and functions currently involved
- `app/workflows/cycle_runner.py`
  - `run_workflow`
  - `_run_telegram_flow`
  - `_handle_telegram_success`
  - `_current_mytelegram_readiness`
  - `_record_cycle_outcome`
- `app/features/my_telegram_local_browser/controller.py`
  - `run_proxied_mytelegram_full_flow`
  - `run_proxied_mytelegram_debug_flow`
  - `_mark_api_creation_retry_ready`
  - `_persist_mytelegram_success`
- `app/features/my_telegram_local_browser/app_creator.py`
  - `create_or_extract_app_credentials`
  - `_inspect_submit_progress`
- `app/features/session/controller.py`
  - `build_session`
- `app/features/session/pyrogram.py`
  - `build_pyrogram_session` (currently writes `state=COMPLETE`)
- `app/features/session/telethon.py`
  - `build_telethon_session`
- `app/features/fivesim/storage.py`
  - `update_account_record`, `load_current_account_record`, `move_account_to_success`
- `app/workflows/rescue_cli.py`
  - partial-state retry routing (`MYTG_PENDING`, `MYTG_API_FORM_PENDING`, `SESSION_PENDING`)

### Current architecture issue
Telegram success currently chains directly into MyTelegram and then session build inside the same cycle. That creates tight coupling and clustered behavior timing per account, and makes pacing/cooldown control harder.

---

## 2) Target Flow (Desired Split Architecture)

## Phase A: Telegram-only cycle
1. Cycle runner handles runtime/proxy/Telegram login only.
2. On Telegram success, stop Phase A.
3. Persist account as pending for later MyTelegram phase.
4. Do **not** call MyTelegram or session build from Phase A.

## Phase B: MyTelegram-only runner (separate process/entrypoint)
1. Select accounts in MyTelegram-pending states.
2. Respect per-account cooldown before any MyTelegram attempt.
3. Run MyTelegram flow only (`run_proxied_mytelegram_full_flow`).
4. On MyTelegram success:
   - set account state for session phase (`SESSION_PENDING`) or optionally run session in a separate phase.
5. On MyTelegram anti-abuse/server block:
   - set cooldown metadata and stop for that account.

## Session build placement
Recommended safest design:
1. Keep session generation as a distinct step after MyTelegram success.
2. Initial split: set `SESSION_PENDING` and let existing rescue/session tooling handle session.
3. Later: add dedicated Session runner to fully decouple all 3 phases.

---

## 3) State Design (Proposed)

Use explicit lifecycle states and keep backward compatibility where needed.

## Canonical states
- `TG_READY` (or keep `TG_LOGGED_IN` as alias for compatibility)
- `MYTG_PENDING`
- `MYTG_IN_PROGRESS`
- `MYTG_COOLDOWN`
- `SESSION_PENDING`
- `COMPLETE`
- `FAILED`

## Allowed transitions
1. `NUMBER_RESERVED -> TG_READY`
2. `TG_READY -> MYTG_PENDING`
3. `MYTG_PENDING -> MYTG_IN_PROGRESS`
4. `MYTG_IN_PROGRESS -> SESSION_PENDING` (MyTelegram success)
5. `MYTG_IN_PROGRESS -> MYTG_COOLDOWN` (server block / cooldown)
6. `MYTG_IN_PROGRESS -> MYTG_PENDING` (retryable non-block failure)
7. `MYTG_COOLDOWN -> MYTG_PENDING` (when cooldown expired)
8. `SESSION_PENDING -> COMPLETE` (session success)
9. `* -> FAILED` for hard-stop terminal failures

## Compatibility note
Existing rescue logic already handles `MYTG_PENDING`, `MYTG_API_FORM_PENDING`, `SESSION_PENDING`. For safest rollout, Phase 1 should keep those working and avoid forced renaming until Phase 2 is stable.

---

## 4) Minimal Safe Implementation Plan

## Phase 1 (smallest, safest change) - do this first
Goal: stop automatic MyTelegram from cycle runner, with minimal behavior churn.

1. In `cycle_runner.py`, on Telegram success:
   - do **not** call `_handle_telegram_success`.
   - persist account as `MYTG_PENDING` (or `TG_READY` + `MYTG_PENDING` metadata).
   - return `CycleResult(status="partial", reason="telegram_ok_mytg_deferred")`.
2. Preserve runtime and current account metadata exactly as today where possible.
3. Do not modify MyTelegram internals yet (`controller.py`, `app_creator.py`).
4. Do not modify session builder logic yet.
5. Keep rescue tools operational so Phase B can still be run manually.

Why this first: it removes clustering pressure immediately with very low break risk.

## Phase 2 (new dedicated MyTelegram runner)
1. Add a new workflow runner (for example `app/workflows/mytelegram_runner.py`).
2. It processes only accounts in MyTelegram-pending states.
3. It respects `next_allowed_mytg_attempt_at` before running.
4. On success:
   - set `SESSION_PENDING`, `rescue_needed` as needed.
5. On anti-abuse/server block:
   - set/refresh cooldown and keep pending for later.
6. Add CLI/job entrypoint to run this runner independently from Phase A.

## Phase 3 (hardening and pacing)
1. Add runner-level pacing between accounts to avoid burst patterns.
2. Add optional `MYTG_IN_PROGRESS` lock state to avoid concurrent dual processing.
3. Normalize state names (`TG_READY`, `MYTG_COOLDOWN`) after compatibility adapters exist.
4. Optionally add dedicated Session runner for full 3-phase architecture.

---

## 5) File-by-File Impact

## `app/workflows/cycle_runner.py`
What changes:
1. Remove direct handoff from Telegram success to `_handle_telegram_success`.
2. Add a lightweight finalize method for Phase A state persistence (`MYTG_PENDING`).
3. Keep job counters behavior (`partial_count`) consistent.

What should not change yet:
1. Runtime clone/retry/hard-reset machinery.
2. Telegram flow logic in `_run_telegram_flow`.
3. Proxy setup logic for Phase A.

## `app/features/my_telegram_local_browser/controller.py`
What changes (Phase 2+):
1. Reuse `run_proxied_mytelegram_full_flow` from dedicated runner.
2. Possibly add small wrapper for account-state mapping in runner context.

What should not change yet (Phase 1):
1. Core anti-abuse/cooldown behavior already implemented.
2. Proxy and app creation internals.

## `app/features/my_telegram_local_browser/app_creator.py`
What changes (later only if needed):
1. No split-architecture changes required for Phase 1.
2. Keep current anti-abuse-aware submit behavior.

What should not change yet:
1. Retry/pacing internals unless Phase 3 tuning is explicitly in scope.

## Session build flow
Files:
- `app/features/session/controller.py`
- `app/features/session/pyrogram.py`
- `app/features/session/telethon.py`

What changes:
1. Phase 1: no direct changes.
2. Phase 2: session should not be invoked by cycle runner; it should trigger only from later phase (`SESSION_PENDING` handling).

What should not change yet:
1. Session generation internals and exports.
2. Existing rescue session path.

## Account storage / state updates
Files:
- `app/features/fivesim/storage.py`
- `app/workflows/rescue_cli.py`

What changes:
1. Ensure Phase A writes deterministic pending markers.
2. In Phase 2, extend rescue/runner state routing for any new states (`MYTG_COOLDOWN`, `TG_READY` alias handling).
3. Keep `next_allowed_mytg_attempt_at` as primary cooldown gate.

What should not change yet:
1. File layout (`active/success/failed`) and pointer mechanics.

## Job runner / CLI entrypoints
Files:
- `app/workflows/job_runner.py`
- `app/workflows/cli.py`
- `app/cli/menu.py`
- optional new `app/workflows/mytelegram_runner.py`

What changes:
1. Add command path to run MyTelegram-only batch separately.
2. Keep current job runner for Phase A loop.
3. Optionally add separate job type later.

What should not change yet:
1. Existing "run active job" semantics for Phase A until new flow is proven.

---

## 6) Risk Analysis

## Biggest risks
1. Breaking Telegram success path by accidentally altering `_run_telegram_flow` behavior.
2. Losing runtime preservation needed for later MyTelegram/session steps.
3. Inconsistent account state when Phase A exits early.
4. Session timing regressions if session is still triggered from old paths.
5. Rescue tooling mismatch if new states are introduced too early.
6. Counter drift (`partial_count` spikes) if job expectations are still "complete in one cycle."

## Risk controls
1. Phase 1 only touches post-Telegram handoff logic.
2. Keep old MyTelegram/session code intact behind separate entrypoints.
3. Use compatibility mapping for states during transition.
4. Add explicit logs: "telegram_phase_complete_mytg_deferred".

---

## 7) Testing Plan (By Phase)

## Phase 1 tests
1. Telegram success path:
   - Expected: account ends in `MYTG_PENDING`, not `COMPLETE`.
   - Expected: `my_telegram.configured` unchanged.
2. Failure path:
   - Existing hard-stop and retry behavior unchanged.
3. No automatic MyTelegram launch:
   - Confirm logs do **not** contain `Switching to proxied HTTP my.telegram flow` after Telegram success.
4. No automatic session build:
   - Confirm logs do **not** contain `session_build_start` in same cycle after Telegram success.

## Phase 2 tests
1. MyTelegram runner success:
   - Expected: `my_telegram.configured=true`, state moves to `SESSION_PENDING`.
2. MyTelegram server block:
   - Expected: cooldown timestamp saved, state `MYTG_COOLDOWN` or pending+cooldown metadata.
3. Cooldown active:
   - Expected: skip attempt, reason `mytelegram_cooldown_active`.
4. Proxy failures:
   - Expected: account remains pending with reason metadata, no state corruption.

## Phase 3 tests
1. Burst control:
   - Verify minimum inter-account delay in MyTelegram runner.
2. Locking:
   - Verify `MYTG_IN_PROGRESS` prevents double-processing.
3. Session handoff:
   - Verify `SESSION_PENDING -> COMPLETE` remains correct.

---

## Recommended Phase 1 (Opinionated)

Implement only this first:
1. Stop `cycle_runner` immediately after Telegram success.
2. Persist account as MyTelegram pending.
3. Return partial result and preserve runtime.
4. Do not touch MyTelegram internals or session internals yet.

This gives the biggest anti-clustering gain with the lowest chance of breaking working Telegram onboarding.
