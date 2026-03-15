# V2 dashboard refresh latency — instrumentation & findings

## How to read timings

1. **Terminal:** lines `V2_INSTRUMENT` and `V2_PERF` (wall time since Python script start).
2. **UI:** expander **Performance timings** → `v2_perf_report` JSON.
3. **Disable logs:** `export V2_PERF_INSTRUMENT=0` (markers stop; block timings still run).

## Instrumented blocks

| Key | What it measures |
|-----|------------------|
| `instr_*` | Wall time at milestone (tabs run in order: Control Center → Journal → Performance → Settings). |
| `block_cc_trade_sync` | Full `run_dashboard_trade_sync` (often **30–90s** when cooldown elapsed). |
| `block_cc_fetch_margins` | Kite margins API. |
| `block_cc_get_exposure_result` | Kite positions/orders + compute. |
| `block_cc_ensure_previous_day_snapshot` | App DB daily_summary upsert if needed. |
| `block_cc_compute_today_summary` | Journal DB `get_trades` today + aggregate. |
| `exposure_call_N_fetch_network_s` | Network portion of exposure. |
| `db_get_trades_closed_today_s` | Journal query for today’s closed trades. |
| `journal_get_enriched_s` | Full Journal path: trades + plans + facts + summary. |
| `perf_get_all_daily_summary_s` | App DB full daily_summary read (**runs every rerun**). |
| `perf_daily_metrics_in_memory_s` | Headline metrics from same rows as full read (**no second DB**). |
| `perf_get_equity_curve_s` | In-memory slice + cumsum (**no third DB**). |
| `plotly_build_figures_s` | Plotly figure construction (Python). |
| `perf_render_equity_charts_s` | Includes `st.plotly_chart` (Python side only; browser serialize not measured). |
| `instr_total_rerun_s` | ≈ total Python time for one rerun. |

## Root cause: full script rerun + all tabs

**Streamlit runs the entire `app_v2.py` on every browser interaction/refresh.**  
All four tab bodies execute every time:

1. **Control Center** — Kite sync (if due), margins, **exposure fetch**, today summary, large HTML table.
2. **Journal** — `get_enriched_trades_and_summary` (journal DB + fact overlay).
3. **Performance** — **one** `get_all_daily_summary_rows` + in-memory metrics/equity (optimized). Plotly + Streamlit charts.
4. **Settings** — config reads.

So even on “Performance” tab, **Control Center and Journal still run**. That dominates when sync runs; otherwise **sum of CC + Journal + Performance** still multiplies work.

## Top 3 bottlenecks (typical)

1. **`block_cc_trade_sync`** — Python + Kite + rebuild + DB when cooldown passed (~30–90s). **Not** “API a few ms” — that’s a different endpoint.
2. **`block_cc_get_exposure_result` / fetch_network** — Second Kite round-trip (positions + orders). Often **hundreds of ms to a few seconds**.
3. **`journal_get_enriched_s`** — Many DB round-trips + enrichment; **0.5–3s** depending on trade count.  
   **Exposure**: second `get_exposure_result` on same rerun reuses CC result (**8s TTL**) — avoids duplicate Kite fetch. See **`V2_PERF_LOAD_OPTIMIZATION.md`**.

**Browser 6–7s** with fast APIs usually means: **Python rerun 2–4s** + **WebSocket payload** (Plotly JSON + large DOM) **2–4s** — browser devtools Network/Performance shows Streamlit WS message size and main-thread time.

## Python vs DB vs browser

| Layer | Symptom |
|-------|--------|
| **Python** | `instr_total_rerun_s` high; block_* keys show where. |
| **DB** | `journal_get_enriched_s`, `perf_get_all_daily_summary_s` high; SQLite usually sub-100ms unless huge tables. |
| **Browser** | Python total modest but user still waits → Plotly + tables + Streamlit rerender. |

## Caching recommendations

1. **daily_summary reads:** Single query per rerun; pass DataFrame into `daily_metrics_from_summary(df)` or compute metrics in one pass — **avoid second full scan**.
2. **Exposure:** Optional TTL cache (e.g. 30s) for `get_exposure_result` when not on Control Center — **tricky** because CC needs fresh; could cache only for Journal hedge path.
3. **Journal:** `@st.cache_data` on `get_enriched_trades_and_summary` keyed by date range + invalidate on sync (already have manual cache; could use Streamlit cache with ttl).
4. **Lazy tabs:** Not native in Streamlit; **workaround** — separate apps or `st.session_state.active_tab` + **if** only render active tab (requires not using four unconditional `with tab_*` blocks).

## Shared query outputs

- Performance: **one** `get_all_daily_summary_rows()` → derive metrics + equity slice in memory.
- Journal + CC: cannot share easily; different grains.

## Query trace (duplicate DB / call counts)

After each rerun, terminal logs **`V2_QUERY_TRACE_SUMMARY`** (JSON by operation: `calls`, `total_ms`, `max_ms`).  
Session JSON: **`query_trace_summary`**, **`query_trace_slowest_15`**.

Recorded paths include:

- `daily_summary.get_all_daily_summary_rows`
- `daily_summary.get_daily_summary_rows_range`
- `daily_summary.daily_metrics_from_summary`
- `equity_curve.pandas_cumsum`
- `journal.fetch_trades` / `journal.get_enriched_trades_and_summary_total`

Full write-up: **`PERFORMANCE_DIAGNOSIS_REPORT.md`**.

## Disable instrumentation

Set `V2_PERF_INSTRUMENT=0` or delete `perf_instrumentation` marks when profiling is done.  
Set `V2_PERF_DIAGNOSIS=0` to stop query trace logging.
