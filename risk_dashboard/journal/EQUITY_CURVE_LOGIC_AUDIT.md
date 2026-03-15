# Equity Curve — logic (updated: lifetime + range)

## Current pipeline

1. **`build_full_history_equity_dataframe(all_rows)`** — sort by `date` ASC, coerce numerics, **`lifetime_cumulative_*` = cumsum over full history**. Adds `date_key`, `row_index_in_full_history`. Duplicate `date_key` rows are kept; `duplicate_date_count = len(df) - nunique(date_key)`.

2. **`slice_visible_equity_range(full_df, from, to)`** — inclusive on `date_key`.

3. **`add_range_cumulative_columns(visible_df)`** — **`range_cumulative_*` = cumsum on visible rows only** (resets at first visible day).

4. **`build_equity_curve_bundle`** — runs 1→2→3 once; exposes validation flags and KPIs.

5. **Performance tab** — **`build_equity_curve_bundle` once** → `render_equity_curve_widget(st, bundle)` (no duplicate bundle).

6. **Widget** — two Plotly charts, two traces each: **Lifetime PnL** + **Range PnL**; **Lifetime R(c)** + **Range R(c)**.

## Definitions

| Series | Definition |
|--------|------------|
| **Lifetime PnL** | Running sum of `realized_pnl` from **first row in full `daily_summary` history** through each day. On visible window, first point includes all PnL **before** From. |
| **Range PnL** | Running sum of `realized_pnl` **only on visible rows**; first visible point = that day’s daily PnL. Last = Σ daily PnL over visible rows. |
| Same for R(c) | On `realized_r_c`. |

## Validation

- Last **range** cumulative PnL = Σ `realized_pnl` over visible rows.
- Last **lifetime** cumulative on last history row = Σ over all history.
- Source: **daily_summary only**. From/To **inclusive** on `daily_summary.date`.

## Debug

`V2_EQUITY_DEBUG=1` — full JSON: history stats, visible stats, validation booleans, `previous_behavior` / `current_behavior`.

## Prior behavior

**Range-local only** was **correct per that definition** but **easy to misread as lifetime equity** → **definition ambiguity + product expectation**, not a math bug on range cumsum.
