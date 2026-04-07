# TODO - CycleRunner Orchestration

- [x] LDPlayer hard reset primitive (backend helper)
- [x] Runtime clone flow (template -> runtime)
- [x] Proxy setup orchestration (SocksTun + IP verify)
- [x] Telegram orchestration (install / launch / flow)
- [x] Failure counting and one-time hard reset
- [x] Clear stop conditions (success, no proxies, no balance/number, unrecoverable, post-reset failure)
- [x] Structured CLI output for workflow run
- [ ] Improve ldconsole copy rc handling (investigate non-zero despite success)
- [ ] Persist recent runtime name in session (memory only) for diagnostics
- [ ] Add watchdog/timeout around Sockstun install to avoid hangs (adb install)
