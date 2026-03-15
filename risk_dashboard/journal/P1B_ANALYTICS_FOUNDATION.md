# P1B — Analytics foundation

## Sticky historical R(c) (canonical rule)

**Business facts** (PnL, counts, plan fields) refresh from operational truth on every run.

**R(c) basis** (capital + risk % + 1R rupees) is **historical fact**: once stored on a row, **normal refresh does not overwrite it** when settings change.

| Stored per row | Meaning |
|----------------|--------|
| `capital_base_rupees_c` | Capital base (₹) as-of first materialization |
| `risk_per_trade_pct_c` | Risk % as-of first materialization |
| `risk_per_trade_rupees_c` | 1R rupees = cap × pct / 100 (persisted) |

**Trade grain:** `r_multiple_c = realized_pnl / risk_per_trade_rupees_c` using **that row’s** `risk_per_trade_rupees_c` only.

**Daily grain:** `realized_r_c = realized_pnl / risk_per_trade_rupees_c`, `avg_r_c` = mean(per-trade PnL / **same row’s** `risk_per_trade_rupees_c`) for trades that day.

### Refresh behavior

1. Recompute PnL, wins/losses, streaks, plan columns, IST dates, etc. from current `trades` / closed history.
2. **fact_trades:** If a row already exists for `stable_trade_id` with `risk_per_trade_rupees_c > 0`, **keep** `capital_base_rupees_c`, `risk_per_trade_pct_c`, `risk_per_trade_rupees_c`; recompute `r_multiple_c` from updated PnL and **preserved** denom. **New** stable ids → current effective settings.
3. **daily_summary:** If the date row exists with `risk_per_trade_rupees_c > 0`, **keep** all three denom fields; refresh PnL/counts; recompute `realized_r_c` / `avg_r_c` with preserved denom. **New** date → current settings.
4. Rows with NULL/zero denom (legacy): backfill denom from **current** settings on next refresh only until denom is set; then sticky.

### What normal refresh does *not* do

- Does **not** rebase historical R(c) when the user changes Settings.
- Does **not** replace stored denominators on existing rows.

### Future explicit rebase (not implemented)

Would: user action → optional date range → rewrite `capital_base_rupees_c`, `risk_per_trade_pct_c`, `risk_per_trade_rupees_c` and recompute `r_multiple_c` / daily R(c) under a chosen basis; audit log recommended.

---

## Analytics objects

| Object | Grain | Store | R(c) |
|--------|-------|-------|------|
| **fact_trades** | `stable_trade_id` | Journal SQLite | Sticky per row |
| **daily_summary** | IST exit calendar date | App DB | Sticky per date row |

**Not analytics truth:** `daily_snapshots_v2`.

## Other rules

- **IST:** Entry/exit calendar dates from timestamps via explicit Asia/Kolkata (UTC `Z` converted; naive → IST).
- **`computed_at_utc`:** Set on each refresh for that row.
- **R(m):** Nullable unless trustworthy margin basis exists.

## Modules

| Module | Role |
|--------|------|
| `journal/fact_trades.py` | fact_trades DDL, sticky refresh |
| `storage/daily_summary.py` | daily fact, sticky denom upsert |
| `analytics_settings.py` | Effective settings **only for new rows / backfill** |
| `journal/P1B_IMPLEMENTATION.md` | Schema, refresh, metrics, checklist |

## R semantics (explicit)

| Symbol | fact_trades column(s) | Definition |
|--------|------------------------|------------|
| **R(plan)** | `planned_risk_rupees`, `r_multiple_plan` | PnL / planned risk when defined; else NULL |
| **R(c)** | `capital_base_rupees_c`, `risk_per_trade_pct_c`, `risk_per_trade_rupees_c`, `r_multiple_c` | Sticky basis; `r_multiple_c` = PnL / `risk_per_trade_rupees_c` |
| **R(m)** | `margin_base_rupees`, `risk_per_trade_rupees_m`, `r_multiple_m` | NULL unless trustworthy margin basis |
