# `daily_summary` — architectural analysis (P1 decision input)

**Task:** Inspect only — no code changes.  
**Goal:** Decide if `daily_summary` can become the primary **daily analytics fact table** (e.g. `fact_daily_realized_pnl`).

---

# 1. Executive Summary

`daily_summary` is a **normalized, one-row-per-calendar-date table** in **`~/.kite/risk_dashboard.db`** that stores **aggregated realized PnL and R metrics** for trades **closed on that date**, plus **optional EOD risk/margin columns** (usually NULL). It is **intended as an EOD analytics snapshot** (module docstring: *“EOD daily metrics snapshots for long-term analytics”*). It is **not** used by `analytics_service_v2.py`. It is **written automatically only for “yesterday” (IST)** the first time you open Control Center after that day, and **never refreshed** if the row already exists—so it can **drift** if journal data is corrected later. **Determinism:** same `trades` rows + same `risk_per_trade_amount` → same aggregates; it does **not** reference `stable_trade_id` or executions. **Verdict:** **Good seed for a daily realized-PnL fact**, but **not sufficient as-is** for P1: needs **refresh strategy**, **IST exit-date attribution**, **stored R denominator**, and **backfill** to be analytics-grade.

---

# 2. Discovery Map

| File | Role |
|------|------|
| **`risk_dashboard/storage/daily_summary.py`** | DDL, `compute_daily_summary`, `upsert_daily_summary`, `get_daily_summary`, **`ensure_previous_day_snapshot`**, `snapshot_daily_summary` (manual) |
| **`risk_dashboard/storage/store.py`** | **`DB_PATH`** → `~/.kite/risk_dashboard.db` |
| **`risk_dashboard/ui/v2/control_center.py`** | **Only consumer:** `ensure_previous_day_snapshot(risk_per_trade)` on each Control Center render (~line 264) |
| **`risk_dashboard/journal/repository.py`** | **`get_trades`** — date filter on **CLOSED** via `substr(exit_time,1,10)` |
| **`risk_dashboard/journal/analytics_service_v2.py`** | **No references** to `daily_summary` |
| **`risk_dashboard/ui/v2/data_helpers.py`** | Parallel logic for **today** only (`compute_today_summary`); does not read/write `daily_summary` |

**Search note:** `snapshot_daily_summary` / `upsert_daily_summary` are only called from `daily_summary.py` and `ensure_previous_day_snapshot`.

---

# 3. Storage Schema

**Database file:** `Path.home() / ".kite" / "risk_dashboard.db"` (same as `daily_snapshots_v2`, `config`). **Not** `journal.db`.

**Table:** `daily_summary` (`_ensure_table` in `daily_summary.py`)

| column | type | pk | unique | nullable | notes |
|--------|------|----|--------|----------|-------|
| `date` | TEXT | YES | PK | NO | `YYYY-MM-DD` — **calendar day key** (caller-defined; ensure path uses **IST**) |
| `realized_pnl` | REAL | — | — | NO | Sum of `trades.realized_pnl` for closed-on-date |
| `realized_R` | REAL | — | — | NO | `realized_pnl / risk_per_trade_amount` at compute time |
| `trades_closed` | INTEGER | — | — | NO | Count of qualifying closed trades |
| `wins` | INTEGER | — | — | NO | closed trades with pnl > 0 |
| `losses` | INTEGER | — | — | NO | closed trades with pnl ≤ 0 |
| `max_consecutive_losses` | INTEGER | — | — | NO | streak by **exit_time ascending** |
| `avg_R` | REAL | — | — | YES | mean(pnl / risk_per_trade) per trade |
| `open_risk_eod` | REAL | — | — | YES | only if `EODSnapshot` passed |
| `open_risk_R_eod` | REAL | — | — | YES | same |
| `positions_without_sl_eod` | INTEGER | — | — | YES | same |
| `margin_utilized_eod` | REAL | — | — | YES | same |
| `created_at` | TEXT | — | — | NO | UTC ISO at first insert |
| `updated_at` | TEXT | — | — | NO | updated on upsert |

**Indexes:** none except **PRIMARY KEY (`date`)**.  
**Constraints:** one row per `date` (`ON CONFLICT(date) DO UPDATE`).

---

# 4. Grain Definition

- **One row = one calendar date string + aggregates for that date.**
- **Semantic grain:** *“All CLOSED trades whose `exit_time` calendar date (first 10 chars of ISO string) equals `date`.”*
- **Not** “trading session” in exchange sense—just **string date on exit timestamp**.
- **Ensure path:** only **yesterday IST** is populated automatically → **at most one new row per app day** from that trigger; **no** automatic fill for today or arbitrary history (except manual `snapshot_daily_summary`).

---

# 5. Stored Fields Inventory

| Field | Classification | Meaning |
|-------|----------------|--------|
| `date` | **Metadata / dimension** | Fact date key |
| `realized_pnl` | **Derived** (from journal) | Sum closed PnL that day |
| `realized_R` | **Derived + config-dependent** | Uses `risk_per_trade_amount` from caller |
| `trades_closed` | **Derived** | Count |
| `wins` / `losses` | **Derived** | Win = pnl > 0 |
| `max_consecutive_losses` | **Derived** | Loss streak along exit order |
| `avg_R` | **Derived + config-dependent** | Per-trade R then mean |
| `open_risk_eod` … `margin_utilized_eod` | **Operational / optional** | Only when `EODSnapshot` supplied; **ensure_previous_day_snapshot passes None** → always NULL today |
| `created_at` / `updated_at` | **Metadata** | Write audit |

**Raw journal fields:** none stored per trade—only aggregates.

---

# 6. Calculation Lineage

1. **`_get_trades_closed_on_date(target_date)`**  
   - `JournalRepository().get_trades(from_date=target_date, to_date=target_date, limit=500)` **without `status`** → SQL returns **OPEN ∪ CLOSED with exit in range**.  
   - Python keeps only **`status == 'CLOSED'`** and **`exit_time[:10] == target_date`**.  
2. **PnL:** `sum(t.realized_pnl or 0)` over that list.  
3. **R:** `pnl / risk_per_trade_amount` per trade; **`realized_R` = total_pnl / risk_per_trade_amount** (same denominator as sum of R only if one trade).  
4. **Source table:** **`trades`** only (via repository). **Not** `executions`. **Not** `stable_trade_id`.  
5. **Deterministic** iff **`trades`** set and **`risk_per_trade_amount`** are fixed; rebuild that changes `realized_pnl` or exit_time → **row becomes stale** until recomputed.

---

# 7. Write / Refresh Behavior

| Behavior | Detail |
|----------|--------|
| **Automatic** | **`ensure_previous_day_snapshot(risk_per_trade_amount)`** — **only if** `get_daily_summary(yesterday_IST)` is **missing** |
| **Trigger** | **Control Center** load (`render_control_center`) |
| **Frequency** | **At most once per IST calendar day** for “yesterday” (first open after midnight IST) |
| **Idempotent** | **Per date:** second call same date → **ON CONFLICT UPDATE** overwrites journal-derived columns — but **ensure** never calls compute again if row exists → **no refresh** |
| **Manual** | `snapshot_daily_summary(date, risk_per_trade, eod_snapshot?)` — full recompute + upsert |
| **Gaps** | If user never opens app, **no row** for that yesterday. Older dates **never** auto-filled. |

---

# 8. Date Attribution Logic

- **Rule:** **Exit date** = **`substr(exit_time, 1, 10)`** compared to `target_date`.  
- **Timezone:** **`exit_time` is whatever is stored on `trades`** (ISO string). **No IST conversion** in `daily_summary`—if `exit_time` is UTC, the **calendar day is UTC’s date**, not necessarily IST trading day.  
- **Not** entry date. **Not** settlement date.

---

# 9. Reliability Assessment

| Dimension | Rating | Comment |
|-----------|--------|--------|
| Deterministic calculations | **GOOD** | Clear sum/count from trades |
| Reproducibility | **MEDIUM** | Recomputable from journal; **row not auto-refreshed** |
| Grain | **GOOD** | One row per date, exit-attributed |
| Date attribution | **RISKY** | String slice on `exit_time` ≠ IST day unless timestamps are IST-aligned |
| Resilience to rebuilds | **MEDIUM** | Rebuild can change PnL/exit; stored row **stale** until manual upsert |
| Schema clarity | **GOOD** | Normalized columns |
| Analytics suitability | **MEDIUM** | Missing refresh, backfill, R basis metadata |

---

# 10. Fit for P1 Analytics (`fact_daily_realized_pnl`)

**Can evolve?** **Yes, as the logical fact** (daily realized PnL + counts by exit date). **Should rename/replace blindly?** **No** — table name is fine; **behavior** must change for P1.

**Why it’s close:** normalized, exit-based PnL aggregation matches common “realized by close day” analytics.  
**Why it’s not enough yet:** write-once-yesterday-only, no `risk_per_trade` snapshot on row, no IST rule, no link to journal version / rebuild, EOD columns unused in auto path.

---

# 11. Required Changes (minimal)

1. **Refresh policy:** recompute upsert for a date when journal sync completes **or** nightly job **or** at least **re-upsert yesterday** every time (not only when missing).  
2. **Backfill:** one-time or incremental fill for all dates with closed trades.  
3. **Store R basis:** e.g. `risk_per_trade_rupees`, `risk_capital_used` on row so `realized_R` is interpretable later.  
4. **Date attribution:** define **IST exit calendar date** explicitly (parse `exit_time` to IST then date).  
5. **Optional:** `journal_rebuilt_at` or `computed_at` for lineage.  
6. **Optional:** move table to `journal.db` for single analytics DB (operational choice).

---

# 12. Alternative Design (`fact_daily_realized_pnl`)

If you prefer a clean break:

| Aspect | Design |
|--------|--------|
| **Grain** | `(calendar_date_ist, account_id?)` — one row per IST day per account |
| **Fields** | `calendar_date_ist`, `realized_pnl`, `trades_closed`, `wins`, `losses`, `max_consecutive_losses`, `avg_risk_rupees`, `realized_r`, `computed_at_utc`, `source='trades_exit_ist'` |
| **Source** | `trades` where `status=CLOSED`, exit mapped to IST date |
| **Refresh** | After each `replace_trades_from_built` or scheduled full recompute for affected dates |

**Practical recommendation:** **Evolve `daily_summary`** with the §11 changes rather than duplicate table—unless you need append-only history (then new table + keep `daily_summary` as cache).

---

# 13. File References

- `risk_dashboard/storage/daily_summary.py` — full logic  
- `risk_dashboard/storage/store.py` — DB path  
- `risk_dashboard/ui/v2/control_center.py` — `ensure_previous_day_snapshot`  
- `risk_dashboard/journal/repository.py` — `get_trades` exit_time filtering  
- `risk_dashboard/journal/analytics_service_v2.py` — no `daily_summary` usage  

---

*End of analysis.*
