# Dashboard & analytics architecture

Architecture map and build pattern for the trading dashboard. **Enhances existing layout**—no wholesale rewrite.

---

## 1. Executive Summary

- **Operational truth** lives in **`journal/`** (trades, plans, sync, repository) and **`broker/`** (live API).
- **App persistence** lives in **`storage/`** (app DB: config, `daily_summary`, snapshots) and **journal DB** (executions, trades, **`fact_trades`**).
- **Analytics facts** are **`fact_trades`** (journal DB) and **`daily_summary`** (app DB). Refresh is owned by **`fact_trades.refresh_*`** and **`daily_summary.refresh_*`**, triggered from **`trade_service`** and UI.
- **Analytics query / semantics** are split across **`fact_trades`** (SQL + aggregates), **`analytics_metrics`** (summary DTOs), **`analytics_service_v2`** (enriched trades + journal UX), and **`analytics_settings`** (effective R(c) inputs). **Target:** treat **`journal/analytics_queries.py`** as the **single import surface** for dashboard-ready reads (re-exports + doc).
- **UI** owns only rendering and composition; **Performance** already reads **`daily_summary`** via **`get_all_daily_summary_rows`**—good. **Control Center** correctly stays operational.

**Main blur:** **`analytics_service_v2`** mixes enrichment (operational + plan), fact overlay, summary choice, and cache—acceptable for Journal, but new widgets should call **query layer** first, then render.

---

## 2. Current Architecture Map

| Area | Folder / modules | Owns today |
|------|------------------|------------|
| **Operational / domain** | `journal/repository`, `trade_service`, `sync_service`, `plan_service`, `order_trade_builder`, `dashboard_sync`, `csv_import`, `expiry_*` | Trade lifecycle, executions, rebuild, plans |
| **Journal DB persistence** | `journal/db.py`, `journal/settings.py` | Schema, migrations, paths |
| **App DB persistence** | `storage/store.py`, `storage/daily_summary.py`, `storage/daily_snapshots.py` | Config, daily fact, EOD snapshots |
| **Fact write path** | `journal/fact_trades.py` (refresh), `storage/daily_summary.py` (refresh), `journal/trade_service.py` (hook) | Materialize facts |
| **Fact read / aggregates** | `fact_trades.py` (query, aggregate, breakdowns, drawdown), `daily_summary.py` (rows, metrics) | Analytics reads |
| **Semantic / summary** | `analytics_metrics.py`, `analytics_service_v2.py`, `analytics_settings.py` | JournalSummary, R semantics, effective settings |
| **Live / intraday** | `ui/v2/data_helpers.py`, `risk/open_exposure.py`, `ui/widgets/open_exposure.py`, `broker/kite_client.py` | Today PnL, exposure, margin |
| **UI pages** | `ui/app_v2.py`, `ui/v2/control_center.py`, `journal_v2.py`, `performance_tab.py`, `ui/pages/journal.py` | Composition + some ad-hoc calls |
| **Broker** | `broker/` | Kite API, normalize |

**Already good boundaries:** broker ↔ operational sync; facts refreshed after rebuild; Performance tab → `daily_summary` only.

---

## 3. Boundary Issues

| Issue | Where | Note |
|-------|--------|------|
| **Mixed enrichment + analytics** | `analytics_service_v2` | Fetches trades, enriches, joins facts, picks summary—fine for Journal; widgets should not duplicate this stack ad hoc |
| **Storage module does analytics** | `daily_summary.py` | Owns both DDL/refresh **and** `daily_metrics_from_summary`—acceptable if **reads** are treated as query API |
| **UI touches DB concepts** | `performance_tab.py` | Builds DataFrame from query functions—OK if only **`get_all_daily_summary_rows`** |
| **Duplicate R semantics** | `enrich_trade` vs facts | Documented deprecated for CLOSED; facts win when joined |
| **Widgets + broker** | `open_exposure`, `margin_utilization` | Correctly operational—not facts |

---

## 4. Target Layering Model

| Layer | Owns | Must NOT own |
|-------|------|----------------|
| **1. Operational / domain** | Trades, plans, sync, reconciliation, live position logic | Dashboard aggregates over closed history (use facts) |
| **2. Persistence** | DB connections, migrations, config CRUD, snapshot write | Business metric definitions |
| **3. Analytics facts** | `fact_trades`, `daily_summary` rows; refresh determinism | UI formatting |
| **4. Analytics query / semantic** | Aggregations, breakdowns, chart-ready lists, `JournalSummary`-like DTOs | Streamlit widgets |
| **5. UI components** | Cards, charts, tables, filters (reusable) | SQL / fact refresh |
| **6. Page composition** | Tab layout, wiring query → renderer | Heavy metric math (delegate to layer 4) |

---

## 5. Current-to-Target Module Mapping

| Module | Target layer | Action |
|--------|--------------|--------|
| `journal/repository.py` | Operational | Keep |
| `journal/fact_trades.py` | Fact + query (trade grain) | Keep; refresh stays here |
| `storage/daily_summary.py` | Fact + query (daily grain) | Keep |
| `journal/analytics_metrics.py` | Query / semantic | Keep |
| `journal/analytics_service_v2.py` | Operational + query (Journal-specific) | Keep; new screens prefer `analytics_queries` |
| `journal/analytics_queries.py` | **Query facade** | **New**—re-exports canonical reads |
| `analytics_settings.py` | Semantic (inputs) | Keep |
| `ui/v2/performance_tab.py` | Page + thin chart prep | Keep; already uses daily query API |
| `ui/v2/control_center.py` | Page + operational | Keep; no fact analytics |
| `ui/v2/data_helpers.py` | Operational (today) | Keep |
| `storage/daily_snapshots.py` | Persistence (operational snapshot) | Keep |
| `broker/*` | Broker | Keep |

---

## 6. Minimal Structural Improvements (done / recommended)

- [x] **`journal/DASHBOARD_ARCHITECTURE.md`** (this file)
- [x] **`journal/analytics_queries.py`** — single entry for dashboard reads (re-exports)
- [ ] Later: **`ui/components/`** — optional; only when second widget shares same card/chart
- Naming: **`refresh_*`** = fact write; **`get_*` / `query_*` / `aggregate_*`** = read; **`render_*`** = UI

---

## 7. Standard Widget Build Pattern

For each future widget:

1. **Business question** — e.g. “Win rate by strategy last quarter”
2. **Grain** — trade / day / strategy / symbol
3. **Source of truth** — `fact_trades` or `daily_summary` (not raw `trades` unless live/open)
4. **Analytics query** — one function in **`analytics_queries`** (or underlying `fact_trades`/`daily_summary`) returning dict/list/DataFrame
5. **Renderer** — Streamlit-only; input = query output
6. **Page composition** — tab calls query then renderer
7. **Validation** — row counts, sum checks vs fact totals where applicable

---

## 8. Recommended Next Step After This Doc

Implement **one** net-new widget using the pattern end-to-end: e.g. **strategy breakdown table** on Performance or Journal—**`analytics_queries.breakdown_strategy(...)`** → renderer → single page section. No new facts.

---

## 9. File-Level References

| Role | Files |
|------|--------|
| Fact trade grain | `journal/fact_trades.py` |
| Fact daily grain | `storage/daily_summary.py` |
| Query facade | `journal/analytics_queries.py` |
| Journal enriched UX | `journal/analytics_service_v2.py` |
| Summary DTOs | `journal/analytics_metrics.py` |
| Refresh hook | `journal/trade_service.py` |
| Performance page | `ui/v2/performance_tab.py` |
| Control Center | `ui/v2/control_center.py` |
| Settings / R(c) inputs | `analytics_settings.py`, `storage/store.py` |
