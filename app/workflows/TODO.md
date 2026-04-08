# Workflow Upgrade Plan (job-based production)

## Completed
- [x] Repo audit and current-flow mapping (2026-04-08)
- [x] Drafted target architecture, job/account states, runtime rules
- [x] Extended Job model/service with target_count, session_type, counters, stop_reason, timestamps
- [x] Added account JSON fields (job_id, session_type, state, runtime_name, preserve, partial_reason, final_status, last_updated_at)
- [x] Stubbed JobRunner scaffold (no execution yet)
- [x] CLI label renamed to "Job tools"

## Key Findings (today)
- Cycle runner clones from template, keeps only one runtime; cleans non-template instances on start; destroys runtime only on hard reset or next pre-run cleanup.
- Account JSON lives under `data/accounts/active/*.json` with pointer `data/runtime/current_account.json`; success path never moves files to `success/`.
- Proxy flow: SocksTun apply -> verify_ip -> check_proxy_ip_allowed; proxy is persisted only after Telegram flow success and consumed/removed on certain failures.
- Telegram flow buys number + enters + fetches SMS via 5sim; hard failures move JSON to `failed/` and uninstall apps; no session generation yet.
- My.telegram/API-id flow exists but is manual/optional; saves API id/hash into the same account record; no retry scheduler.

## Architecture Decisions (to implement)
- Introduce `Job` with target counts, session_type, status, stop_reason, completed/partial counters.
- Track per-account lifecycle/status fields (reserved -> proxy -> tg_done -> mytg_pending -> session_pending -> complete/failed/paused).
- Persist runtime metadata on account JSON (runtime_name, backend, last_stop_reason, preserved flag).
- Runtime naming convention to reflect state (see below).

## Phased Implementation
1) **Data layer prep**
   - Extend job model/service with target qty, session_type, counters, stop reasons.
   - Extend account JSON schema (+migration helper) for lifecycle fields and runtime meta.
2) **State machine wiring**
   - Define enums/constants for job + account statuses; update creators/writers to use them.
   - Update proxy/telegram/my.telegram/session flows to set new states + partial markers.
3) **Job runner**
   - Build loop that runs cycles until target or stop condition; reuse existing CycleRunner internally.
   - Surface stop reasons (no proxies, no balance/numbers, manual pause) to job state.
4) **Runtime lifecycle**
   - On partial success (tg done but session pending), keep runtime alive and rename per convention; skip cleanup of preserved runtimes.
   - On complete or hard failure, retire runtime as today.
5) **Session handling**
   - Wire session_type dispatch placeholders; mark session completion in account + counters.
   - Add hooks for future retry of my.telegram/session generation.
6) **CLI/UX**
   - Add job creation inputs (target qty, session type), job status display, and resume/pause controls.
7) **Rescue/retry tools**
   - Listing of partial accounts, ability to resume my.telegram/session on preserved runtimes.

## Runtime Naming (proposed)
- `TG_DONE__MYTG_PENDING__{phone}` for Telegram complete but my.telegram not finished.
- `TG_DONE__SESSION_PENDING__{phone}` when Telegram ok, session generation pending.
- `COMPLETE__{session_type}__{phone}` when fully done.
- `FAILED__{reason}__{phone}` (short reason) only when runtime can be safely retired.

## Open Questions / Follow-ups
- Decide retention TTL for preserved runtimes to avoid clutter.
- Confirm whether to move successful JSONs to `data/accounts/success/` or keep active with status flag.
- Align my.telegram storage (`data/accounts/*.json`) with 5sim storage dirs to avoid divergence.
