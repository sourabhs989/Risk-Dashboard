# Journal Module (V1)

Trade journaling for F&O: sync executions from Kite, group into trades, add manual plans and screenshots.

## Layout

- **repository** – SQLite persistence (executions, trades, trade_plans)
- **sync_service** – Kite orders → executions (idempotent, NFO only, recent window)
- **trade_service** – Group executions into open/closed trades
- **plan_service** – CRUD for trade plans, screenshot save, computed RR/max risk
- **UI** – `risk_dashboard.ui.pages.journal` (Streamlit Journal page)

## One-time historic import

**Do not** run from Streamlit or on dashboard startup.

From project root:

```bash
python scripts/import_historic_trades.py
```

Requires Kite auth (`.env` with `KITE_API_KEY`, `KITE_API_SECRET` and a valid token, e.g. from the Auth page).  
Kite `orders()` returns current-day orders only; the script syncs those and runs grouping. For older history, run the script daily or use any broker-specific historic API if available.

## Debug script

```bash
python scripts/journal_debug.py
```

Prints last 20 executions, open trades, and plans for the current month.
