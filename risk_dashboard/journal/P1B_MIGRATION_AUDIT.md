# P1B migration & cleanup audit (read-only analysis)

No code changes recommended in this document—roadmap only.

---

## 1. Executive Summary

**New facts are wired for write + partial read, not for most UI yet.**

- **`fact_trades`**: Populated on rebuild / manual refresh; **Journal V2 summary cards** can switch to **`journal_summary_from_facts`** when filters allow (no symbol filter, not Open-only). **Trade rows** still come from **`get_trades` + `enrich_trade`** with **live** `get_risk_per_trade_rupees_c()`—not per-row sticky R(c) in the table.
- **`daily_summary`**: Refreshed after rebuild + optional full refresh; **Control Center** only calls **`ensure_previous_day_snapshot`** (yesterday backfill). **`daily_metrics_from_summary()`** is **not referenced by any UI**—no best/worst day / cumulative chart from facts yet.
- **Control Center “today”** metrics (**daily PnL, daily R, wins/losses**) are **100% operational**: **`data_helpers.compute_today_summary`** → **`JournalRepository.get_trades`** (today’s closed).

**Main gap:** Trade table + intraday Control Center remain on **operational + current settings**; **historical R(c)** sticky semantics are **only guaranteed in facts**, not yet in the main table display. **Daily analytics charts** should move to **`daily_summary`** but nothing consumes it in UI yet.

---

## 2. Current Analytics Usage Map

| Screen / component | Metrics shown | Code path | Data source |
|--------------------|---------------|-----------|-------------|
| **Journal V2 — Trades tab** | Per-row PnL, R(c) label, open/closed tables | `get_enriched_trades_and_summary` → `fetch_trades` → `enrich_trade` | **Operational** `trades` + plans; R(c) on row = **live** `analytics_settings` |
| **Journal V2 — Summary cards** | Trades count, total PnL, total R(c), win %, expectancy, max DD R(c) | Same entry; summary = `compute_summary(closed)` **or** `journal_summary_from_facts` | **Mixed**: facts when allowed; else **enriched** closed list |
| **Journal V2 — P1B expander** | Manual refresh | `refresh_fact_trades` + `refresh_all_daily_summary` | **Facts** (write only) |
| **Journal V1 (`pages/journal.py`)** | Open/closed tables (display dicts) | `get_trades_for_display` | **Operational** |
| **Control Center** | Daily realized PnL, daily R, wins/losses, streak, margin, exposure, snapshot payload | `compute_today_summary` | **Operational** `get_trades` (today); R denom = **live** `get_risk_per_trade_amount()` |
| **Control Center** | Yesterday backfill | `ensure_previous_day_snapshot` | **daily_summary** (write, optional read not shown) |
| **Control Center** | Snapshot save | `upsert_snapshot` / `get_snapshot` | **daily_snapshots_v2** (operational) |
| **Performance tab (app_v2)** | Placeholder | — | N/A |
| **Nudge engine** | daily_R, etc. | Fed from Control Center state | **Operational** (today) |

---

## 3. Fact Adoption Assessment

| Area | Status | Notes |
|------|--------|--------|
| **Journal summary cards** | **B. Partial** | Uses **`fact_trades`** aggregate when no symbol filter & not Open-only; **max_drawdown_R** from facts is **0** (not computed on fact path); symbol filter forces **legacy** `compute_summary` |
| **Journal trade table enrichment** | **C. Legacy** | Always **`get_trades` + enrich_trade**; per-row R(c) not sticky |
| **Performance summaries** | **C. Legacy** | No Performance UI |
| **R summaries (closed range)** | **B. Partial** | Totals from facts when adopted; table still live R(c) |
| **Drawdown / equity curve** | **C. Legacy** | Only in-card max DD from **enriched** path when facts not used; no equity series from **daily_summary** |
| **Daily PnL views (historical)** | **C. Legacy** | **daily_summary** filled but **no chart/screen** reads it |
| **Strategy / symbol / time-of-day** | **C. Legacy** | Not built; **fact_trades** has dimensions unused by UI |
| **Control Center metrics** | **C. Legacy** + snapshot | Correctly **operational** for “now”; not fact-based |

---

## 4. Redundant / Legacy Logic to Retire (eventually)

| Location | What | Why redundant / risky |
|----------|------|------------------------|
| **`analytics_service_v2.enrich_trade`** | `r_multiple_c` from **`get_risk_per_trade_rupees_c()`** | Duplicates fact logic; **not sticky**—settings change relabels history in the table |
| **`analytics_service_v2.compute_summary`** | Full journal summary from enriched list | Redundant when **`aggregate_fact_closed`** covers same range with **sticky R(c)** |
| **`journal_summary_from_facts`** | `max_drawdown_R = 0` | **Wrong** vs enriched path when facts used—users see missing DD |
| **`analytics_metrics.portfolio_metrics_from_agg`** | `gross_profit` comment “not in aggregate” | Stale comment—SQL has gross; low risk |
| **Dual summary paths** | Fact vs `compute_summary` | **Inconsistent** DD and edge counts when mixed filters |
| **`daily_metrics_from_summary`** | Defined in **`daily_summary.py`** | **Unused**—dead API until Performance tab |
| **V1 `journal.py`** | Parallel tables without facts | Duplicate UX path; long-term consolidate on V2 + facts |

---

## 5. Cleanup Priorities

### P0 (fix before trusting R(c) in UI at scale)

1. **Journal table R(c) vs sticky facts** — Either read **`r_multiple_c` + denom from `fact_trades`** join by `stable_trade_id`, or label table as “R(c) at current settings” until migrated.
2. **`journal_summary_from_facts` drawdown** — Either compute ordered cumulative R(c) from **`fact_trades`** or keep **enriched** DD when facts used (avoid **0**).

### P1 (before more dashboard features)

3. **Performance tab** — **daily_summary** time series + **`daily_metrics_from_summary`**; single read path.
4. **Single summary builder** — One function: range → **`aggregate_fact_closed`** + optional DD query; deprecate duplicate **`compute_summary`** for closed-range totals when facts fresh.

### P2

5. V1 journal deprecation or read-only redirect.
6. **Control Center** optional: show yesterday’s **`daily_summary.realized_r_c`** for consistency (still keep today operational).

---

## 6. Target Source-of-Truth Map

| Metric family | Target source |
|---------------|----------------|
| Trade-level PnL, win/loss, holding, plan fields | **`fact_trades`** (refresh from `trades`) |
| Per-trade **R(c)** (historical) | **`fact_trades.r_multiple_c`** + sticky denom columns |
| Per-trade **R(plan)** | **`fact_trades.r_multiple_plan`** |
| Daily realized PnL, daily R(c), streaks by day | **`daily_summary`** |
| Best/worst day, cumulative PnL curve | **`daily_summary`** ordered by date |
| **Today** intraday PnL / R / streak | **Operational** `trades` (or today row in **daily_summary** after close—optional) |
| Open risk, margin, guardrails | **Broker + exposure** (operational) |
| Save snapshot payload | **daily_snapshots_v2** only |

---

## 7. Dashboard Migration Roadmap (ordered)

| Step | Migrate | From | To | Why | Risk |
|------|---------|------|-----|-----|------|
| 1 | Journal closed-row **R(c)** display | `enrich_trade` live denom | **`fact_trades`** join | Sticky history | Low if fact refreshed |
| 2 | Journal summary **max_drawdown_R** when facts on | 0 or enriched | **SQL ordered cumulative** on **`fact_trades`** | Consistency | Low |
| 3 | Performance **daily bar/line chart** | N/A | **`daily_summary`** | Canonical daily fact | Low |
| 4 | Performance **best/worst/cumulative** | N/A | **`daily_metrics_from_summary`** | Already implemented | Low |
| 5 | Strategy/symbol breakdowns | N/A | **`fact_trades`** GROUP BY | Dimensions exist | Medium |
| 6 | Time-of-day | N/A | **`fact_trades.entry_hour`** | Already on fact | Medium |
| 7 | Retire **compute_summary** for closed-range | enriched | facts only | Single path | Medium (filters) |

---

## 8. What Should Remain Outside Facts

- **Live margin / utilization** — Broker state, not historical mart.
- **Open positions / open risk** — Exposure service + Kite.
- **Guardrails (daily R stop, SL coverage)** — Need **today’s** behavior; operational OK.
- **daily_snapshots_v2** — Session/memory; not reproducible analytics.
- **Executions / raw fills** — Operational; facts derive from trades.
- **Auth / session** — Never in facts.

---

## 9. Post-Cleanup Target State

- **Journal closed analytics** (summary + row R(c)) read **fact_trades** after refresh; open rows still **trades** (or fact with is_open).
- **Any daily/historical PnL or R(c) chart** reads **daily_summary** only.
- **Control Center** stays **operational** for live + snapshot; optional yesterday from **daily_summary**.
- **Legacy** `compute_summary` / live `enrich_trade` R(c) **deprecated** for closed trades or clearly labeled.
- **No** analytics truth from **daily_snapshots_v2**.

---

## 10. File-Level References

| File | Role |
|------|------|
| `ui/v2/journal_v2.py` | Journal UI; `get_enriched_trades_and_summary`; P1B refresh button |
| `ui/pages/journal.py` | V1 journal; `get_trades_for_display` |
| `journal/analytics_service_v2.py` | `fetch_trades`, `enrich_trade`, `compute_summary`, fact lazy refresh, `journal_summary_from_facts` |
| `journal/analytics_metrics.py` | `journal_summary_from_facts`, `aggregate_fact_closed` |
| `journal/fact_trades.py` | Fact DDL, refresh, aggregates |
| `storage/daily_summary.py` | Daily fact, sticky upsert, **`daily_metrics_from_summary`** (unused) |
| `ui/v2/data_helpers.py` | **`compute_today_summary`**, **`get_trades_closed_today`** |
| `ui/v2/control_center.py` | **`ensure_previous_day_snapshot`**, **`compute_today_summary`**, **`daily_snapshots`** |
| `storage/daily_snapshots.py` | **daily_snapshots_v2** |
| `journal/trade_service.py` | Post-rebuild **refresh_fact_trades** + **refresh_daily_summary_range** |
