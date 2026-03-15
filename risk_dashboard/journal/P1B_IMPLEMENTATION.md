# P1B — Full implementation (approved design)

## 1. Analytics architecture summary

| Layer | Object | Role |
|-------|--------|------|
| Operational | `trades`, `trade_plans`, journal DB | Source of truth for lifecycle & PnL |
| Trade fact | **`fact_trades`** (journal DB) | One row per `stable_trade_id`; plan join; sticky R(c); R(plan); R(m) NULL |
| Daily fact | **`daily_summary`** (app DB) | One row per IST exit calendar date; sticky R(c); refreshable PnL |
| Non-analytics | **`daily_snapshots_v2`** | Control Center / operational only |

## 2. Grain definitions

- **`fact_trades`:** exactly one row per **`stable_trade_id`** (trades without stable id omitted until rebuild).
- **`daily_summary`:** one row per **`date`** = **IST calendar date of exit** for CLOSED trades attributed that day.

## 3. Schema changes

### Journal DB — `fact_trades`

| Column | Semantics |
|--------|-----------|
| `stable_trade_id` | PK |
| `trade_date`, `exit_date` | IST calendar dates from `entry_time` / `exit_time` |
| `planned_risk_rupees` | Plan / SL-derived 1R(plan) ₹ |
| **`r_multiple_plan`** | **R(plan)** = PnL / planned_risk when defined |
| **`capital_base_rupees_c`**, **`risk_per_trade_pct_c`**, **`risk_per_trade_rupees_c`** | Sticky **R(c)** basis |
| **`r_multiple_c`** | **R(c)** = PnL / `risk_per_trade_rupees_c` (row’s own denom) |
| **`margin_base_rupees`**, **`risk_per_trade_rupees_m`**, **`r_multiple_m`** | **R(m)** scaffold; NULL unless basis exists |
| `computed_at_utc` | Last refresh UTC |

Migrations: `ALTER` adds `capital_base_rupees_c`, `risk_per_trade_pct_c` on legacy DBs.

### App DB — `daily_summary`

| Column | Semantics |
|--------|-----------|
| `date` | PK, IST exit day |
| `realized_pnl`, counts, gross_* | Refreshed from journal |
| **`capital_base_rupees_c`**, **`risk_per_trade_pct_c`**, **`risk_per_trade_rupees_c`** | Sticky **R(c)** |
| **`realized_r_c`**, **`avg_r_c`** | Daily **R(c)** using row’s denom |
| `realized_R`, `avg_R` | Legacy mirror for UI compat |
| `computed_at_utc` | Last refresh |

Added via `ALTER`: `flat_trades_count`, `risk_per_trade_rupees_c`, `realized_r_c`, `avg_r_c`, `computed_at_utc`, `gross_profit`, `gross_loss`, `capital_base_rupees_c`, `risk_per_trade_pct_c`.

## 4. Refresh behavior

1. **`refresh_fact_trades()`** — Load prior facts → per `stable_trade_id` preserve denom if `risk_per_trade_rupees_c > 0`; else current settings. Recompute PnL, IST dates, **R(plan)**, **R(c)** from sticky denom. Delete orphan stable ids.
2. **`refresh_daily_summary_for_date` / `_range` / `_all`** — Per date: if row has sticky denom, refresh PnL only; recompute **R(c)** with preserved denom. New dates → current settings once.
3. **After `rebuild_trades_from_executions`** — `refresh_fact_trades()` + `refresh_daily_summary_range` on built closed exit IST dates (or `refresh_all_daily_summary` if none).
4. **Journal UI** — Optional “Refresh fact_trades + daily_summary”; first open may call `refresh_fact_trades()` if table empty.

**Normal refresh does not rebase** stored **R(c)** bases.

## 5. Metric definitions

| Metric | Definition |
|--------|------------|
| **R(plan)** | `r_multiple_plan` = realized_pnl / `planned_risk_rupees`; NULL if no plan risk |
| **R(c)** trade | `r_multiple_c` = realized_pnl / **row’s** `risk_per_trade_rupees_c` |
| **R(c)** daily | `realized_r_c` = sum(PnL that day) / **row’s** `risk_per_trade_rupees_c`; `avg_r_c` = mean(pnl_i / same denom) |
| **R(m)** | NULL unless `margin_base_rupees` set |

**IST dates:** `datetime.fromisoformat`; `Z` → UTC then **Asia/Kolkata**; naive → **IST**.

## 6. Files changed (P1B)

- `journal/fact_trades.py`
- `journal/P1B_ANALYTICS_FOUNDATION.md`
- `journal/P1B_IMPLEMENTATION.md` (this file)
- `journal/trade_service.py`
- `journal/analytics_service_v2.py`
- `journal/analytics_metrics.py`
- `storage/daily_summary.py`
- `ui/v2/journal_v2.py`

## 7. Known limitations

- Trades without **`stable_trade_id`** excluded from **fact_trades** until rebuild.
- **R(m)** not populated without margin basis mart.
- Legacy **daily_summary** / fact rows with NULL denom backfill once from current settings then stick.
- Explicit **historical restatement** of R(c) not implemented (future action).

## 8. Manual validation checklist

- [ ] Rebuild → `fact_trades` row count = trades with stable id.
- [ ] Change Settings → re-run refresh → old fact rows’ **cap/pct/risk_rupees_c** unchanged.
- [ ] New trade after settings change → new fact row uses **new** denom.
- [ ] Daily row **realized_r_c × risk_per_trade_rupees_c ≈ realized_pnl** for that day.
- [ ] Journal summary (no symbol filter) aligns with **fact_trades** aggregate when facts loaded.
- [ ] Control Center still loads; **daily_snapshots_v2** unchanged.
