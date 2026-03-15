"""
Analytics query layer — dashboard read API (no Streamlit).

Widgets/pages should prefer imports from here for:
  - fact_trades aggregates & breakdowns
  - daily_summary series & headline metrics
  - closed-range summary (facts-first)

Fact refresh (write) stays in fact_trades / daily_summary / trade_service.
Operational live state: ui/v2/data_helpers, open_exposure — not here.
"""
from __future__ import annotations

# --- Trade grain (fact_trades) ---
from risk_dashboard.journal.fact_trades import (
    aggregate_fact_closed,
    fact_breakdown_entry_hour,
    fact_breakdown_holding_bucket,
    fact_breakdown_strategy,
    fact_breakdown_symbol,
    load_facts_by_stable_trade_ids,
    max_drawdown_r_c_closed_range,
    query_fact_trades,
)

# --- Daily grain (daily_summary, app DB) ---
from risk_dashboard.storage.daily_summary import (
    daily_metrics_from_rows,
    daily_metrics_from_summary,
    get_all_daily_summary_rows,
    get_daily_summary,
)

# --- Semantic summaries ---
from risk_dashboard.journal.analytics_metrics import journal_summary_from_facts

# --- Equity curve (daily_summary, filtered range) ---
from risk_dashboard.journal.equity_curve_queries import (
    EquityCurveBundle,
    build_equity_curve_bundle,
    build_full_history_equity_dataframe,
    equity_curve_dataframe_from_rows,
    get_equity_curve_data,
)

__all__ = [
    "aggregate_fact_closed",
    "daily_metrics_from_rows",
    "daily_metrics_from_summary",
    "fact_breakdown_entry_hour",
    "fact_breakdown_holding_bucket",
    "fact_breakdown_strategy",
    "fact_breakdown_symbol",
    "get_all_daily_summary_rows",
    "get_daily_summary",
    "EquityCurveBundle",
    "build_equity_curve_bundle",
    "build_full_history_equity_dataframe",
    "equity_curve_dataframe_from_rows",
    "get_equity_curve_data",
    "journal_summary_from_facts",
    "load_facts_by_stable_trade_ids",
    "max_drawdown_r_c_closed_range",
    "query_fact_trades",
]
