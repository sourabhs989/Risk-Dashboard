# daily_summary — canonical writer contract

## Source of truth (per day)

**Same closed-trade set as Journal / `repository.get_trades(CLOSED, …)`:**

| Rule | Applied in `_closed_trades_by_exit_date_ist()` |
|------|-----------------------------------------------|
| Status | `CLOSED` |
| exit_time | NOT NULL |
| Deleted positions | Excluded via `build_position_key_from_trade_row` + `is_position_key_deleted` |
| Day bucket | IST calendar date of `exit_time` (`exit_date_ist`) |
| PnL | `realized_pnl` per trade, summed per day |

## Writers (who touches `daily_summary`)

| Path | When | What |
|------|------|------|
| **`refresh_daily_summary_range`** | Iterates each calendar day in [start,end] | Upserts row per day from `_closed_trades_by_exit_date_ist()` |
| **`refresh_all_daily_summary`** | Journal “Refresh fact_trades + daily_summary”, after **rebuild_trades** | Calls range(min_date..max_date) over all IST days that have ≥1 close |
| **`refresh_daily_summary_for_date`** | `ensure_previous_day_snapshot` when **yesterday** row missing | Single day upsert |
| **`snapshot_daily_summary`** | Explicit EOD snapshot API | Upserts one day (optional EOD fields) |
| **`upsert_daily_summary`** | Internal | INSERT or ON CONFLICT UPDATE (sticky R(c) cols preserved) |

**Canonical rebuild:** `refresh_all_daily_summary()` — full span of journal closes, deterministic.

## Past bugs (fixed)

1. **Deleted filter missing** — `_closed_trades_by_exit_date_ist` counted deleted trades → daily ≠ Journal.
2. **Partial range after rebuild** — `trade_service` only refreshed `[min,max]` of **that rebuild’s** closes → other days (e.g. Mar 10) stayed **stale** with old/wrong `realized_pnl`. Now always **`refresh_all_daily_summary()`** after rebuild.

## Reconciliation

```python
from risk_dashboard.storage.daily_summary import validate_daily_summary_vs_journal
ok, errs = validate_daily_summary_vs_journal("2026-03-09", "2026-03-14")
```

CLI:

```bash
# If upsert-only refresh still shows wrong Mar 9/10: wipe + rebuild (stop Streamlit first)
python -m risk_dashboard.scripts.rebuild_daily_summary --wipe \
  --validate-from 2026-03-09 --validate-to 2026-03-14

# Debug builder for one IST day (must match Journal sum that day)
python -m risk_dashboard.scripts.rebuild_daily_summary --print-by-d 2026-03-10
```

Deleted-position keys must match Journal: builder uses `_row_to_trade` (same as repository), not raw `dict(r)`.

## daily_snapshots_v2

Operational only — **not** the equity grain. Equity / Performance use **`daily_summary`**.
