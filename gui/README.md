# GUI Control Panel Layer

This folder adds an **isolated desktop GUI control panel** on top of the existing CLI automation project.

The CLI flow in `main.py` remains the source of truth and is intentionally unchanged.

## Why this is isolated

- Existing workflow logic (`app/workflows/*`, feature modules, job/session/proxy services) is untouched.
- GUI data access is routed through `gui/services/*`.
- GUI writes are limited to explicit proxy-file actions and 5sim config save actions only.
- No automatic destructive actions run on startup.

## Structure

```text
gui/
  app.py
  main_window.py
  theme.py
  router.py
  state/
    view_models.py
    dummy_data.py
    real_data.py
  services/
    jobs_service.py
    accounts_service.py
    proxies_service.py
    fivesim_service.py
    job_control_service.py
    preflight_service.py
    job_logs_service.py
    sessions_service.py
    runtimes_service.py
    logs_service.py
    settings_service.py
    common.py
  utils/
    ui_actions.py
  views/
    dashboard_view.py
    jobs_view.py
    accounts_view.py
    proxies_view.py
    fivesim_view.py
    sessions_view.py
    runtimes_view.py
    settings_view.py
    logs_view.py
  widgets/
    sidebar.py
    header.py
    stat_card.py
    table_panel.py
    status_badge.py
    action_bar.py
  assets/
    icons/
```

## Run the GUI

From project root:

```powershell
python -m gui.app
```

or:

```powershell
.\.venv\Scripts\python.exe -m gui.app
```

## Current real integrations (read-only)

- Jobs: `data/runtime/jobs.json`, `data/runtime/current_job.json`
- Accounts: `data/accounts/active`, `data/accounts/success`, `data/accounts/failed`
- Runtime state: `data/runtime/browser_state/*.json`
- Sessions export inventory: `sessions/<phone_key>/`
- Logs: `logs/app.log` (newest lines first)
- Settings map: `.env`, `config/*.toml`, key folders
- 5sim defaults: `config/fivesim.toml`
- Jobs: `data/runtime/jobs.json`, `data/runtime/current_job.json`
- Per-job logs: `logs/jobs/<job_id>.log` (when running via job runner)

## Limited write actions enabled

- Proxy add/import/delete (explicit button-triggered only):
  - `app/features/proxy/proxy-list.txt` (SOCKS5 pool)
  - `app/features/proxy/http-proxy-list.txt` (HTTP pool)
- 5sim defaults save (explicit button-triggered only):
  - `config/fivesim.toml`
- Jobs (explicit button-triggered only):
  - create/select active/run/pause via `JobService` + `JobRunner`
- Supported formats:
  - `host:port`
  - `host:port:user:pass`

## Remaining safety constraints

- GUI does not modify job/account/session structures.
- GUI does not auto-run workflow operations.
- GUI does not delete sessions or account files.
- Future workflow controls are intentionally labeled as next phase.

## Future integration path

Extend `gui/state/real_data.py` and keep parsing/mutation logic in `gui/services/*`:

- Jobs: `app.jobs.service.JobService`
- Accounts/orders/runtime pointers: `app.features.fivesim.storage`
- Runtime inventory: `app.features.emulator.manager` / `app.features.emulator.ldplayer`
- Sessions: `app.features.session.*` and `sessions/` export folder
- Proxies: `app.features.proxy.service.ProxyManager`
- Diagnostics/logs: `app.workflows.diagnostics.Diagnostics` and `logs/app.log`
