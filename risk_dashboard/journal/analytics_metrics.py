"""
P1B centralized metrics — formulas explicit; prefer fact_trades / daily_summary.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from risk_dashboard.journal.analytics_service_v2 import EnrichedTrade, JournalSummary
from risk_dashboard.journal.fact_trades import (
    aggregate_fact_closed,
    fact_breakdown_entry_hour,
    fact_breakdown_holding_bucket,
    fact_breakdown_strategy,
    fact_breakdown_symbol,
    max_drawdown_r_c_closed_range,
)


@dataclass
class PortfolioMetrics:
    total_realized_pnl: float
    closed_trades: int
    open_trades: int
    wins: int
    losses: int
    flats: int
    win_rate: Optional[float]
    avg_win_inr: Optional[float]
    avg_loss_inr: Optional[float]
    payoff_ratio: Optional[float]  # avg_win / abs(avg_loss)
    profit_factor: Optional[float]  # gross_profit / gross_loss
    expectancy_r_c: Optional[float]
    avg_holding_minutes: Optional[float]
    total_r_c: float
    avg_r_c: Optional[float]


def journal_summary_from_facts(
    exit_from: Optional[str], exit_to: Optional[str]
) -> Optional[JournalSummary]:
    """If fact_trades has closed rows in range, summary from facts (R(c) persisted)."""
    agg = aggregate_fact_closed(exit_from, exit_to)
    n = int(agg.get("n") or 0)
    if n <= 0:
        return None
    wins = int(agg.get("wins") or 0)
    losses = int(agg.get("losses") or 0)
    win_rate = wins / n if n else None
    awr = agg.get("avg_win_r_c")
    alr = agg.get("avg_loss_r_c")
    expectancy = None
    if win_rate is not None and awr is not None and alr is not None:
        expectancy = (win_rate * awr) - ((1 - win_rate) * abs(alr or 0))
    max_dd = max_drawdown_r_c_closed_range(exit_from, exit_to)
    return JournalSummary(
        trades_count=n,
        total_pnl=float(agg.get("total_pnl") or 0),
        total_R=float(agg.get("total_r_c") or 0),
        total_R_c=float(agg.get("total_r_c") or 0),
        win_rate=win_rate,
        expectancy_R=expectancy,
        max_drawdown_R=max_dd,
        avg_win_R=float(awr) if awr is not None else None,
        avg_loss_R=float(alr) if alr is not None else None,
    )


def portfolio_metrics_from_agg(agg: Dict[str, Any], open_count: int = 0) -> PortfolioMetrics:
    n = int(agg.get("n") or 0)
    wins = int(agg.get("wins") or 0)
    losses = int(agg.get("losses") or 0)
    flats = int(agg.get("flats") or 0)
    aw = agg.get("avg_win_inr")
    al = agg.get("avg_loss_inr")
    payoff = None
    if aw is not None and al is not None and al != 0:
        payoff = abs(aw / al) if al else None
    gp = float(agg.get("gross_profit") or 0)
    gl = float(agg.get("gross_loss") or 0)
    pf = (gp / gl) if gl and gl > 0 else None
    total_r = float(agg.get("total_r_c") or 0)
    avg_r = (total_r / n) if n else None
    return PortfolioMetrics(
        total_realized_pnl=float(agg.get("total_pnl") or 0),
        closed_trades=n,
        open_trades=open_count,
        wins=wins,
        losses=losses,
        flats=flats,
        win_rate=wins / n if n else None,
        avg_win_inr=float(aw) if aw is not None else None,
        avg_loss_inr=float(al) if al is not None else None,
        payoff_ratio=payoff,
        profit_factor=pf,
        expectancy_r_c=None,
        avg_holding_minutes=float(agg["avg_holding_minutes"]) if agg.get("avg_holding_minutes") else None,
        total_r_c=total_r,
        avg_r_c=avg_r,
    )


def closed_range_summary_from_facts_or_enriched(
    exit_from: Optional[str],
    exit_to: Optional[str],
    symbol_contains: Optional[str],
    status: Optional[str],
    closed_enriched: List[EnrichedTrade],
) -> JournalSummary:
    """
    P1C: default closed-range summary from fact_trades when no symbol filter
    and not Open-only; else operational compute_summary(closed_enriched).
    """
    from risk_dashboard.journal.analytics_service_v2 import compute_summary

    if status != "OPEN" and not (symbol_contains or "").strip():
        fact = journal_summary_from_facts(exit_from, exit_to)
        if fact is not None and fact.trades_count > 0:
            return fact
    return compute_summary(closed_enriched)


# Dimension breakdowns (fact_trades); UI optional later
breakdown_strategy = fact_breakdown_strategy
breakdown_symbol = fact_breakdown_symbol
breakdown_entry_hour = fact_breakdown_entry_hour
breakdown_holding_bucket = fact_breakdown_holding_bucket


def merge_summary_fact_first(
    exit_from: Optional[str],
    exit_to: Optional[str],
    closed_enriched: List[EnrichedTrade],
    fallback_summary: JournalSummary,
) -> JournalSummary:
    fact = journal_summary_from_facts(exit_from, exit_to)
    if fact is not None and fact.trades_count == len(closed_enriched):
        return fact
    return fallback_summary
