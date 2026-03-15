# P1A — Metric contract (capital, risk, R)

Foundation for trusted **capital base**, **risk %**, and explicit **R** bases before P1 analytics facts.

## Canonical settings

| Key | Meaning |
|-----|--------|
| `analytics.capital_base_rupees` | User-defined capital base (₹) for R(c) |
| `analytics.risk_per_trade_pct` | User-defined risk per trade as **percent** of capital (e.g. `1.0` = 1%) |

Initialized by `init_default_config()` (same defaults as journal: 1M, 1%).

## Fallback order

### Capital base (`effective capital_base_rupees`)

1. `analytics.capital_base_rupees` if present and > 0  
2. else `journal.manual_capital_value` if present and > 0  
3. else `open_exposure.risk_capital` if present and > 0  
4. else **1_000_000**

**Implementation:** `risk_dashboard.analytics_settings.get_effective_capital_base_rupees()`

### Risk per trade % (`effective risk_per_trade_pct`)

1. `analytics.risk_per_trade_pct` if present and > 0  
2. else `journal.risk_per_trade_pct` if present and > 0  
3. else **1.0**

**Implementation:** `risk_dashboard.analytics_settings.get_effective_risk_per_trade_pct()`

> **Note:** After first run, `init_default_config` may set both `analytics.*` and `journal.*`. Saving from **Settings → Analytics** writes both so paths stay aligned.

## R definitions (exact)

| Symbol | Formula | When |
|--------|---------|------|
| **planned_risk_rupees** | Plan field, or \|entry − SL\| × qty (LONG/SHORT) | Plan or SL available |
| **r_multiple_plan** | `trade_pnl / planned_risk_rupees` | CLOSED + planned_risk_rupees > 0 |
| **risk_per_trade_rupees_c** | `capital_base_rupees × risk_per_trade_pct / 100` | Always (effective settings) |
| **r_multiple_c** | `trade_pnl / risk_per_trade_rupees_c` | CLOSED + denom > 0 |
| **margin_base_rupees** | TBD per day/trade | Only when basis exists |
| **risk_per_trade_rupees_m** | `margin_base_rupees × risk_per_trade_pct / 100` | margin_base > 0 |
| **r_multiple_m** | `trade_pnl / risk_per_trade_rupees_m` | denom > 0 |

## Implemented now

- **Shared helpers:** `analytics_settings.py` (capital, %, `risk_per_trade_rupees_c`, R(m) stubs).
- **Daily R (Control Center):** `data_helpers.compute_today_summary()` — `daily_R = daily_pnl / risk_per_trade_rupees_c` (no hardcoded 1%).
- **daily_summary:** Caller passes `get_risk_per_trade_amount()` → same R(c) denominator.
- **Journal enrich + summary:** `analytics_service_v2` — explicit `planned_risk_rupees`, `r_multiple_plan`, `risk_per_trade_rupees_c`, `r_multiple_c`; **totals / expectancy / drawdown use R(c)** only.
- **Legacy:** `EnrichedTrade.r_multiple` = `r_multiple_c` for backward compatibility.
- **Settings UI:** Capital base + risk % under V2 Settings; persists `analytics.*` + mirrors `journal.*`.

## Pending (not P1A)

- **Historical R(m):** No persisted daily margin base → `margin_base_rupees` / `r_multiple_m` remain **NULL** in enrich unless caller supplies basis.
- **Margin mart / fact_trades:** Out of scope.

## Manual validation

- [ ] Settings: change capital / % → Save → reload → values persist.
- [ ] Daily R moves when risk % changes (same PnL, different denominator).
- [ ] Journal summary “total R” matches sum of per-trade R(c) for closed trades.
- [ ] Old installs without `analytics` section still get sensible defaults via fallback.
