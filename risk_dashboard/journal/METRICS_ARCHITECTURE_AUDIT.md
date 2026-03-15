# Metrics & settings architecture audit (pre-P1)

**Task:** Analysis only — no code changes.  
**Focus:** Current metric definitions, settings, R logic, and fit for **R(c)** / **R(m)**.

---

# 1. Executive Summary

Settings live in **`~/.kite/risk_dashboard.db`** → **`config`** table (`section`, `key`, JSON value). Two **independent** capital concepts already exist: **`journal.manual_capital_value`** + **`journal.risk_per_trade_pct`** (used for **Journal ESTIMATED R** and plan fallbacks), and **`open_exposure.risk_capital`** (used for **open risk %** and **Control Center daily R**). **Control Center daily R** uses a **hardcoded 1%** (`RISK_PER_TRADE_PCT = 0.01` in `data_helpers`) — **not** `journal.risk_per_trade_pct`. **Trade-level R** in Journal is **heterogeneous**: per-trade denominator = plan risk → SL distance × qty → **manual_capital × journal.risk_pct**. **`daily_summary.realized_R`** uses **`get_risk_per_trade_amount()`** = **open_exposure.risk_capital × 1%**. So **“R” already means at least four different things** by module. Supporting **R(c)** and **R(m)** cleanly requires **naming**, **one settings contract**, and **persisting denominators** when storing facts.

---

# 2. Current Settings / Config Model

| Section | Key | Type (stored) | Default | Used for |
|---------|-----|---------------|---------|----------|
| **journal** | `capital_mode` | str | `manual` | ESTIMATED R path; broker mode TODO |
| **journal** | `manual_capital_value` | float | 1_000_000 | **1R rupees** when ESTIMATED: `cap × risk_per_trade_pct/100` |
| **journal** | `risk_per_trade_pct` | float | **1.0** (= 1%) | ESTIMATED planned_risk_rupees |
| **journal** | `week_start` | str | Monday | Date presets only |
| **open_exposure** | `risk_capital` | float | 1_000_000 | Open risk **%**, per-position risk %, **daily R** denominator (via `data_helpers`) |
| **open_exposure** | `green_threshold` / `yellow_threshold` | float | 1.5 / 3.0 | Exposure tile colors |
| **margins** | `max_used_margin_pct`, `green_max`, `yellow_max` | float | 0.66, 0.55, 0.66 | Margin KPI thresholds (stored); Control Center also passes these into `margin_dashboard_view` |
| **hedge** | `cheap_premium_threshold` | float | 60 | Hedge UI |
| **expiry_reconciliation** | … | | | Not R-related |

**Storage:** `store.set_config` / `get_config` → SQLite **`config`** (`PRIMARY KEY (section, key)`).  
**Settings UI:** V2 **Settings** tab only exposes expiry reconciliation — **no UI** for journal capital / risk % or open_exposure risk_capital (defaults from `init_default_config`).

**There is no** single `capital_base_rupees` name — closest are **`journal.manual_capital_value`** and **`open_exposure.risk_capital`** (often equal by default, **not guaranteed**).

---

# 3. Current Metrics Inventory

| Metric | Where | Persisted? | Code |
|--------|-------|------------|------|
| **Realized PnL (trade)** | Journal trades | DB `trades.realized_pnl` | Builder |
| **Total PnL (period)** | Journal summary cards | No | `analytics_service_v2.compute_summary` → sum closed PnL |
| **Daily realized PnL** | Control Center, snapshot payload | snapshot JSON; not in daily_summary auto path | `data_helpers.compute_today_summary` |
| **Trade R (`r_multiple`)** | Journal enrichment | No | `enrich_trade`: PnL / planned_risk |
| **total_R** | Journal summary | No | Sum of `r_multiple` |
| **win_rate** | Journal summary | No | wins / n |
| **expectancy_R** | Journal summary | No | win_rate×avg_win_R − (1−win_rate)×avg_loss_R |
| **avg_win_R / avg_loss_R** | Journal summary | No | Mean R on wins / losses |
| **max_drawdown_R** | Journal summary | No | Cumulative R by exit_time, peak−trough |
| **daily_R** | Control Center KPI | No | `daily_pnl / risk_per_trade` (open_exposure × **1% fixed**) |
| **realized_R (day)** | `daily_summary` | Yes | `realized_pnl / risk_per_trade_amount` (caller’s rupees) |
| **avg_R (day)** | `daily_summary` | Yes | Mean(pnl / same rupee denominator) |
| **Margin utilized %** | Control Center | snapshot | `used_margin / total_margin × 100` (`kite_normalize`) |
| **Open risk ₹ / %** | Control Center | snapshot | Exposure engine vs `risk_capital` |
| **Positions without SL** | Control Center | snapshot | Count |
| **Per-position Risk (R)** | Positions table | No | `risk_rupees / risk_per_trade` in open_exposure (uses **open_exposure risk_capital** and implicit 1% in helper paths) |
| **Profit factor / payoff** | — | Not implemented | — |

---

# 4. Formula Audit

| Metric | Numerator | Denominator | Source | Config-dependent? |
|--------|-----------|-------------|--------|-------------------|
| **Trade realized PnL** | (exit−entry)×qty (LONG/SHORT rules) | — | `trades` | No |
| **Daily realized PnL** | Σ `realized_pnl` closed today | — | `get_trades_closed_today` | No |
| **Journal trade R** | `realized_pnl` | **planned_risk**: (1) plan `planned_risk_rupees`, else (2) \|entry−SL\|×qty, else (3) `manual_capital × journal.risk_pct/100` | `analytics_service_v2.enrich_trade` | Yes (basis varies) |
| **total_R** | Σ trade R | — | Same as sum of heterogeneous R | Yes |
| **win_rate** | count(pnl>0) | n | closed enriched | No |
| **avg_win_R** | Σ R on wins | # wins | | Yes (per trade R) |
| **avg_loss_R** | Σ R on losses | # losses | | Yes |
| **expectancy_R** | win_rate×avg_win_R − (1−win_rate)×avg_loss_R | — | | Yes |
| **max_drawdown_R** | max(peak_cum_R − cum_R) | — | exit_time order | Yes |
| **Control Center daily_R** | Σ today PnL | **`open_exposure.risk_capital × 0.01`** | `data_helpers` | Yes (capital only; **% fixed 1%**) |
| **daily_summary.realized_R** | Σ day PnL | **`get_risk_per_trade_amount()`** = same as above | `daily_summary.compute_daily_summary` | Yes |
| **daily_summary.avg_R** | mean(pnl / risk_per_trade_rupees) | implicit per-trade same ₹ | | Yes |
| **Margin %** | used_margin | total_margin = net + debits | Kite margins API | No |
| **Open risk %** | total_risk_rupees | risk_capital | open_exposure | Yes |

**Determinism:** PnL from `trades` is deterministic given DB. **R** is deterministic given chosen denominator; **denominator differs by module**.

---

# 5. Current R Logic

**“1R” today is not one thing:**

1. **Journal PLAN R:** 1R = **`trade_plans.planned_risk_rupees`** (user/plan computed).
2. **Journal INITIAL_SL R:** 1R = **distance entry→SL × qty** (plan).
3. **Journal ESTIMATED R:** 1R = **`journal.manual_capital_value × journal.risk_per_trade_pct / 100`**.
4. **Control Center / daily_summary R:** 1R = **`open_exposure.risk_capital × 0.01`** — **ignores `journal.risk_per_trade_pct`**.

**daily_summary.realized_R:** fixed rupee denominator passed in = **`data_helpers.get_risk_per_trade_amount()`** → **open_exposure × 1%**.

**Trade-level R** is **not** always plan-based; falls through to ESTIMATED when no plan/SL.

**Mixed concepts:** Same symbol “R” on Journal cards aggregates **plan-based and capital-based** trade Rs in one **total_R** — **not comparable** across trades without checking `r_basis`.

---

# 6. Architectural Problems

1. **Two capitals + two risk % sources:** `journal.*` vs `open_exposure.risk_capital` + **hardcoded 1%** in `data_helpers`.
2. **Journal total_R** sums **incommensurable** R multiples when bases differ (PLAN vs ESTIMATED).
3. **No margin-based R** anywhere persisted; broker `capital_mode` stub still uses manual capital.
4. **No settings UI** for journal/open_exposure — drift unnoticed.
5. **daily_snapshots** JSON mixes margin + journal daily PnL + guardrail strings — not a metric contract.
6. **Profit factor / payoff** absent.

---

# 7. Recommended Metric Model

| Symbol | Definition | Denominator (1R rupees) |
|--------|------------|-------------------------|
| **R(plan)** | PnL / planned risk | Plan or SL-derived (current PLAN/INITIAL_SL) |
| **R(c)** | PnL / (capital_base × risk_pct/100) | **Single** `capital_base_rupees` × `risk_per_trade_pct/100` — recommend **alias or unify** `journal.manual_capital_value` + `journal.risk_per_trade_pct` |
| **R(m)** | PnL / (margin_base × risk_pct/100) | **margin_base_rupees** at **time of trade or day** × same **risk_pct** (or separate m-pct if desired) |

**User inputs (recommended):**  
- `capital_base_rupees` (R(c))  
- `risk_per_trade_pct` (shared or separate for c vs m)  
- `margin_base_rupees` policy: e.g. **EOD total_margin** or **available+used** snapshot per day for R(m) history  

**Compute layer:** **`analytics_service_v2`** (and facts tables) — **not** UI.  
**Store vs read:** **Persist** `risk_per_trade_rupees_c`, `risk_per_trade_rupees_m`, and **basis** on **fact_trade** / **fact_daily** when building P1 so history survives config changes.

---

# 8. Historical Reproducibility

| Metric | Need |
|--------|------|
| **R(plan)** | Plan row + trade PnL (have) |
| **R(c)** | Stored **capital_base** + **pct** at close date **or** single current config (loses history if user changes) |
| **R(m)** | **Margin base at that date** — must **snapshot** `total_margin` (or chosen base) **per day**; current **`daily_snapshots_v2`** has margin % not R(m); **`daily_summary`** doesn’t store margin base |
| **Cumulative R(c)/R(m)** | Same as per-trade + sum with **consistent** denominator per definition |

**Missing today:** time-series **margin base**; **journal settings version** on facts.

---

# 9. Should We Implement R(c)/R(m) Now?

**Option B (recommended):** **Finish P1 fact layer first** (daily realized, refresh policy, IST date), **then** add R(c)/R(m) **in the same fact schema** with stored denominators.  

**Why:** Metric **definitions** should be fixed **before** wide persistence; current **R chaos** would propagate into facts if you only store “R” without basis. Implementing R(c)/R(m) **now** without facts still helps **Journal UI** if you **label** bases — but **P1 priority** is **one capital % contract** + **align data_helpers with journal** (quick win) before full R(m) (needs margin history).

---

# 10. Minimal Change Surface (when implementing)

- **`store.py` / init_default_config:** keys for `capital_base_rupees`, optional `margin_base_mode`, snapshot schedule  
- **`data_helpers.py`:** replace hardcoded 1% with **`journal.risk_per_trade_pct`** or shared helper  
- **`analytics_service_v2.py`:** compute `r_multiple_c`, `r_multiple_m` when margin base available; expose `r_basis` enum extended  
- **`daily_summary.py`:** columns `realized_R_c`, `risk_per_trade_rupees_c`, optional `margin_base_eod`, `realized_R_m`  
- **Control Center / snapshot:** optional margin base in payload  
- **Settings UI:** edit journal + open_exposure + new fields  
- **Fact tables (P1):** `fact_daily_realized_pnl` + basis columns  

---

# 11. File-Level References

| File | Role |
|------|------|
| `storage/store.py` | Config defaults, DB path |
| `journal/analytics_service_v2.py` | enrich_trade R hierarchy, compute_summary |
| `ui/v2/data_helpers.py` | daily R, risk_per_trade = capital×**0.01** |
| `ui/v2/config.py` | DEFAULT_RISK_CAPITAL, RISK_PER_TRADE_PCT, guardrail constants |
| `storage/daily_summary.py` | realized_R, avg_R vs caller denominator |
| `storage/daily_snapshots.py` | JSON KPI blob |
| `broker/kite_normalize.py` | margin % |
| `ui/widgets/open_exposure.py` | risk_capital, risk_rupees |
| `ui/v2/control_center.py` | snapshot payload, ensure_previous_day_snapshot |
| `ui/v2/journal_v2.py` | Summary cards (expectancy, DD) |

---

*End of audit.*
