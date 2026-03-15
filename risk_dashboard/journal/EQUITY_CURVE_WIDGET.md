# Equity curve widget + reconciliation

## Data alignment (Journal vs Performance)

- **daily_summary** rows = realized PnL grouped by **IST exit calendar date** (`exit_date_ist` in `daily_summary.compute_daily_summary`).
- **Journal** closed-trade filters now use the **same IST exit date** (`repository.get_trades`), not `substr(exit_time,1,10)` (UTC calendar). That mismatch caused Journal “March” totals to differ from March `daily_summary` sums.

## Widget

- Shell: `ui/v2/dashboard_widget.py` (`render_dashboard_widget`).
- Analytics: `build_equity_curve_bundle` in `journal/equity_curve_queries.py` (single slice, sorted rows, range-local cumulative).
- Render: `ui/widgets/equity_curve_widget.py`.

## Reconciliation

For range `[from, to]`:

- Σ `realized_pnl` over `daily_summary` rows in range = last point **cumulative PnL** on the curve (range-local).
- Same for R(c). Footer + metrics row expose sums for cross-check with Journal **closed PnL** for the same dates.

## Refresh

If totals still diverge, refresh **fact_trades + daily_summary** from Journal so app DB matches journal closes.
