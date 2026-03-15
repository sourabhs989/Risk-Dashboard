# V2 load optimization (implemented)

## 1. Top bottlenecks (before)

| Bottleneck | Effect |
|------------|--------|
| **Double Kite exposure fetch** | Control Center and Journal each called `get_exposure_result()` → **two full** positions + orders + GTT round-trips per rerun (~0.5–3s+ each). |
| **Triple `daily_summary` reads on Performance** | `get_all_daily_summary_rows` + `daily_metrics_from_summary()` (second full SQL scan) + `get_equity_curve_data` → `get_daily_summary_rows_range` (third SQL). |
| **Plotly PnL hover payload** | Per-row formatted INR strings in `customdata` → larger WebSocket payload. |

## 2. Changes made

### A. Exposure fetch dedupe (`open_exposure.py`)

- **`EXPOSURE_FETCH_TTL_SEC = 8`**: If `last_exposure_result` exists and last fetch was within TTL and not `force_recalculate_exposure`, **return cached result without calling Kite**.
- **Same Streamlit rerun**: CC runs first (fetch + compute); Journal’s `_hedge_symbols_from_exposure()` → second `get_exposure_result()` → **cache hit**, no second network.
- **Refresh / hedge override / delete position**: Existing code clears `last_exposure_result`; **`last_exposure_fetch_ts`** reset to `0` so the next call always fetches.

**Safe:** Live exposure still updates every refresh (new rerun after Refresh) and whenever cache is cleared. Within one automatic rerun, CC and Journal see identical exposure (correct).

### B. Single `daily_summary` read for Performance (`performance_tab.py` + `daily_summary.py` + `equity_curve_queries.py`)

- **`daily_metrics_from_rows(all_rows)`** — same math as `daily_metrics_from_summary()`, no DB.
- **`equity_curve_dataframe_from_rows(slice_rows)`** — same cumsum logic as `get_equity_curve_data`, no DB.
- Performance tab: **one** `get_all_daily_summary_rows()`; filter rows in memory for date range; metrics + equity from that list.

**Safe:** Identical inputs → identical metrics and equity series. `get_equity_curve_data()` unchanged for tests/other callers.

### C. Lighter Plotly PnL trace (`equity_curve_charts.py`)

- PnL figure `customdata`: numeric pairs + hover `₹%{...:,.0f}` — **same visual hover**, smaller serialized trace.

## 3. Layers touched

| Layer | Change |
|-------|--------|
| **Repository / DB** | Performance: **1** app-DB read per rerun (was 3 for that tab). |
| **Analytics** | In-memory metrics + equity from shared row list. |
| **Widget / broker** | Exposure: **1** Kite fetch per rerun when CC runs first (was 2). |
| **Page** | No layout change. |

## 4. Caching / safety

| Mechanism | Cached | Safe because |
|-----------|--------|--------------|
| Exposure TTL | `OpenExposureResult` for 8s | Cleared on Refresh; hedge/delete forces refetch; same rerun = same broker snapshot. |
| Performance rows | None (single read per rerun) | No stale analytics — read once, compute in memory. |

## 5. Duplicate work removed

- **Second + third SQL** on `daily_summary` during Performance tab execution.
- **Second Kite exposure fetch** on every rerun (Journal after CC).

## 6. Before vs after (typical)

| Metric | Before (indicative) | After |
|--------|---------------------|--------|
| `daily_summary` queries per rerun (Performance path) | 3 | **1** |
| Kite exposure network calls per rerun | 2 | **1** (unless TTL expired / cache cleared) |
| `perf_daily_metrics_from_summary_s` | DB + Python | **`perf_daily_metrics_in_memory_s`** (~µs–ms) |
| `query_trace`: `daily_metrics_from_summary` + `get_daily_summary_rows_range` | 2× per refresh | **0** on Performance (only `get_all_daily_summary_rows`) |

Re-measure with **Performance timings** JSON: expect lower `instr_total_rerun_s` when sync skipped, fewer `exposure_call_2_*` entries (Journal should not appear as second full fetch if CC ran).

## 7. Follow-ups (not done)

- Lazy tab execution (only active tab) — larger UX/architecture decision.
- `st.cache_data` on journal enrich — risky for stale trades; module cache already helps.
