# 5sim integration

What’s included
- Service client (`service.py`) using 5sim REST (`/v1/user/*`).
- Config loader (`config.py`) with `.env` overrides.
- Models and JSON storage for active orders and account records.
- CLI submenu (Main menu option 12) for balance, buy number, check SMS, cancel, finish, list orders.
- Telegram flow auto-polls 5sim SMS and pastes the code into the app.

API key
- Put `FIVESIM_API_KEY=<token>` in `.env` or set `api_key` in `config/fivesim.toml`.
- Optional overrides: `FIVESIM_COUNTRY`, `FIVESIM_OPERATOR`, `FIVESIM_SERVICE`, `FIVESIM_BASE_URL`, `FIVESIM_TIMEOUT`, `FIVESIM_MAX_RETRIES`.

Commands/features
- Main menu → `12) Activate 5sim` then:
  1) Check balance
  2) Buy number (prompts for country/product/operator; defaults come from config)
  3) Check SMS for active order (prints last SMS/code)
  4) Cancel order
  5) Finish/mark success (calls `/finish`)
  6) Show stored active orders
- Telegram flow: after phone submission it polls 5sim for SMS, enters the code, and marks the order.

Storage
- Active account JSON: `data/accounts/active/<phone>.json` (provider=fivesim, order_id, country, operator, product, price, status, sms_code, timestamps).
- Orders runtime JSON: `data/runtime/fivesim_orders.json` keeps order status/SMS history for resuming later.
- Current pointer: `data/runtime/current_account.json`.

Extending to other providers
- Mirror the structure under `app/features/<provider>/` with `config.py`, `models.py`, `service.py`, `storage.py`.
- Keep CLI wiring minimal by following the submenu pattern used for 5sim in `app/cli/menu.py`.
- Reuse the JSON schema: provider, order_id, phone_number, country, operator, product, price, status, sms/code, created_at, updated_at.
