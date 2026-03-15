# Performance diagnosis — dashboard refresh path

**Status:** Evidence from instrumentation + Streamlit execution model.  
**Run once:** Start app with `V2_PERF_INSTRUMENT=1` (default), refresh browser, read terminal `V2_QUERY_TRACE_SUMMARY` + expander **Performance timings** → `query_trace_summary`, `query_trace_slowest_15`, `instr_total_rerun_s`, block keys.

---

## 1. Page refresh time breakdown (template)

Fill from your machine after one cold refresh (numbers vary with DB size and Kite):

| Segment | Where measured | Typical role |
|--------|----------------|--------------|
| **Total rerun** | `instr_total_rerun_s` | Full Python script for one rerun |
| **Session/filter** | `instr_1_*` … before tabs | Usually small |
| **Control Center** | `block_cc_trade_sync`, `block_cc_get_exposure_result`, … | Often largest when sync due |
| **Journal** | `journal_get_enriched_s`, `journal.get_enriched_trades_and_summary_total` | DB + enrichment |
| **Performance** | `perf_get_all_daily_summary_s`, `perf_daily_metrics_from_summary_s`, Plotly blocks | Duplicate `daily_summary` reads |
| **Settings** | After `09_after_settings` | Small |

**Streamlit:** On refresh, the **entire** `app_v2.py` runs top-to-bottom. All tab bodies execute every rerun unless gated (currently not gated).

---

## 2. Top slowest operations (how to read)

From **`query_trace_slowest_15`** (single invocations, this rerun):

| Operation | Meaning | Frequency / refresh |
|-----------|---------|---------------------|
| `daily_summary.get_all_daily_summary_rows` | Full table SELECT | 1× (Performance) |
| `daily_summary.daily_metrics_from_summary` | **Second** full SELECT on `daily_summary` | 1× (duplicate scan) |
| `daily_summary.get_daily_summary_rows_range` | Filtered SELECT | 1× per equity path (+ any other caller) |
| `equity_curve.pandas_cumsum` | DataFrame work only | 1× |
| `journal.fetch_trades` | Journal DB trades query | 1× per `get_enriched` (cache miss) |
| `journal.get_enriched_trades_and_summary_total` | Full enrich path | 1× per cache miss |

**Call counts** are in **`query_trace_summary`**: `{ "name": { "calls", "total_ms", "max_ms", "rows_last" } }`.

---

## 3. Duplication findings

| Finding | Evidence |
|---------|----------|
| **Two full `daily_summary` scans per rerun** | `get_all_daily_summary_rows` + `daily_metrics_from_summary` both `ORDER BY date` full reads. |
| **Equity path adds a third read** | `get_equity_curve_data` → `get_daily_summary_rows_range` (subset, still extra round-trip). |
| **All tabs every rerun** | CC + Journal + Performance + Settings all run; CC can hit Kite + sync. |
| **Journal cache** | Second rerun same filters: `journal_enriched_cache_hit` → fewer journal DB hits. |

Static CSS/config: not traced as heavy in blocks; material cost usually **secondary** to rerun + network + Plotly payload.

---

## 4. Root cause classification

| Primary | Verdict |
|---------|--------|
| **Repeated DB reads** | **Yes** — duplicate `daily_summary` full scans; journal + app DB separate. |
| **Repeated analytics** | **Partial** — metrics recomputed from second scan instead of reusing first DataFrame. |
| **Figure construction** | **Measurable** — `plotly_build_figures_s`; usually smaller than CC/Journal unless huge series. |
| **Full Streamlit rerun** | **Yes** — dominant structural cause: all widgets/tabs execute. |
| **Static file re-read** | **Low** — not observed as top block. |
| **Browser** | **Often 2–4s** of perceived delay after Python returns — WS + Plotly + tables. |

---

## 5. No-change recommendations (priority)

1. **Single `daily_summary` read per rerun** — load once; derive metrics + equity slice in memory.  
2. **Lazy tab execution** — only run body of active tab (largest win for non-CC users).  
3. **TTL or session cache for exposure** when CC not focused (careful: CC needs fresh).  
4. **Reduce Plotly payload** (fewer traces, smaller hover) if Network shows huge WS messages.  
5. **Trade sync cooldown / background** — avoid blocking full rerun on sync.

---

## Primary questions (evidence-based)

| # | Question | Answer |
|---|----------|--------|
| 1 | Full script rerun on refresh? | **Yes** — Streamlit model. |
| 2 | Each widget re-query DB? | **Journal + Performance + CC** each have own paths; Performance doubles app DB scan. |
| 3 | Same datasets loaded multiple times? | **`daily_summary` full table twice** minimum; equity adds range query. |
| 4 | Analytics recomputed vs reused? | Metrics path **re-reads** table instead of reusing first load. |
| 5 | Plotly expensive? | **Non-trivial**; compare `plotly_build_figures_s` to `instr_total_rerun_s`. |
| 6 | Tables/AgGrid prep? | Traced in CC/Journal blocks; large HTML tables add payload. |
| 7 | Static content material? | **Usually no** vs rerun + Kite + duplicate DB. |
| 8 | Bottleneck bucket | **Combination:** full rerun + duplicate reads + CC network + browser render. |

---

## Instrumentation map

| Hook | File |
|------|------|
| Page marks + `finalize_query_trace` | `ui/app_v2.py` |
| `record_query` | `storage/daily_summary.py` (`get_all`, `get_range`, `daily_metrics_from_summary`) |
| `record_query` | `journal/equity_curve_queries.py` (pandas segment) |
| `record_query` | `journal/analytics_service_v2.py` (`fetch_trades`, total enrich) |
| Aggregator | `ui/v2/perf_instrumentation.py` |

**Disable noise:** `export V2_PERF_INSTRUMENT=0` — query trace still logs if `V2_PERF_DIAGNOSIS=1`; set both `0` to silence.
