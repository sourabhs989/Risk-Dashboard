# P1C — Analytics cleanup (implemented)

## Summary

- **Journal CLOSED rows:** R(c) from **`fact_trades`** join by `stable_trade_id` (sticky); OPEN unchanged.
- **Journal summary (no symbol filter):** **`journal_summary_from_facts`** including **max_drawdown_R** from facts ordered by `exit_time`.
- **Performance tab:** Charts + metrics from **`daily_summary`** only (`get_all_daily_summary_rows`, `daily_metrics_from_summary`).
- **Breakdowns:** `fact_breakdown_strategy|symbol|entry_hour|holding_bucket` in **`fact_trades.py`**; re-exported via **`analytics_metrics`**.
- **Legacy:** `enrich_trade` R(c) documented deprecated for CLOSED; Control Center untouched.

## Drawdown (fact path)

`max_drawdown_r_c_closed_range`: CLOSED in exit_date range → ORDER BY **exit_time ASC** → cumulative **SUM(r_multiple_c)** → peak-to-trough max drop (same algorithm as legacy **compute_summary** on per-trade R(c)).

## Files changed

- `journal/fact_trades.py` — drawdown, `load_facts_by_stable_trade_ids`, breakdowns
- `journal/analytics_service_v2.py` — fact overlay, `closed_range_summary_from_facts_or_enriched`
- `journal/analytics_metrics.py` — drawdown in summary, closed_range helper, breakdown imports
- `storage/daily_summary.py` — `get_all_daily_summary_rows`
- `ui/v2/performance_tab.py` — new
- `ui/app_v2.py` — Performance tab
