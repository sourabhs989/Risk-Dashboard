"""
Journal V2 analytics: trade fetch, R enrichment (P1A explicit R(c) / R(plan)), summary metrics.
Summary aggregates use R(c) only for comparable total R / expectancy / drawdown.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional, Tuple

from risk_dashboard.analytics_settings import get_risk_per_trade_rupees_c
from risk_dashboard.journal.models import TradeRow
from risk_dashboard.journal.repository import JournalRepository
from risk_dashboard.storage.store import get_config

logger = logging.getLogger(__name__)

RBasisPlan = Literal["PLAN", "INITIAL_SL"]


@dataclass
class EnrichedTrade:
    """Trade enrichment: explicit plan vs capital R; R(m) scaffold."""
    trade: TradeRow
    holding_time_seconds: Optional[float] = None
    # Plan / SL-defined risk only (not capital fallback)
    planned_risk_rupees: Optional[float] = None
    r_basis_plan: Optional[RBasisPlan] = None
    r_multiple_plan: Optional[float] = None
    # Capital-based R(c); CLOSED rows prefer fact_trades sticky basis when joined
    risk_per_trade_rupees_c: float = 0.0
    r_multiple_c: Optional[float] = None
    capital_base_rupees_c: Optional[float] = None  # from fact when present
    risk_per_trade_pct_c: Optional[float] = None
    # Margin-based scaffold
    margin_base_rupees: Optional[float] = None
    risk_per_trade_rupees_m: Optional[float] = None
    r_multiple_m: Optional[float] = None
    # Legacy: r_multiple == r_multiple_c; planned_risk_amount == planned_risk_rupees or None
    planned_risk_amount: Optional[float] = None
    r_basis: Optional[str] = None  # legacy mirror of r_basis_plan or "CAPITAL"
    r_multiple: Optional[float] = None  # deprecated: use r_multiple_c


@dataclass
class JournalSummary:
    """Summary using R(c) for all R aggregates (comparable across trades)."""
    trades_count: int
    total_pnl: float
    total_R: float  # sum of r_multiple_c (R(c))
    total_R_c: float  # explicit alias
    win_rate: Optional[float]
    expectancy_R: Optional[float]  # R(c) basis
    max_drawdown_R: float  # R(c) cumulative
    avg_win_R: Optional[float]
    avg_loss_R: Optional[float]


def get_journal_config() -> Dict[str, Any]:
    """Journal UI prefs; capital/risk for enrich use analytics_settings effective values."""
    capital_mode = get_config("journal", "capital_mode", "manual") or "manual"
    week_start = (get_config("journal", "week_start", "Monday") or "Monday").strip()
    return {
        "capital_mode": capital_mode,
        "manual_capital_value": get_config("journal", "manual_capital_value", 1000000.0),
        "risk_per_trade_pct": get_config("journal", "risk_per_trade_pct", 1.0),
        "week_start": week_start,
    }


def fetch_trades(
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    status: Optional[str] = None,
    symbol_contains: Optional[str] = None,
    strategy: Optional[str] = None,
    limit: int = 2000,
) -> List[TradeRow]:
    repo = JournalRepository()
    return repo.get_trades(
        from_date=date_from,
        to_date=date_to,
        status=status,
        symbol_filter=symbol_contains,
        limit=limit,
    )


def enrich_trade(
    trade: TradeRow,
    plan_lookup: Dict[int, Any],
    config: Dict[str, Any],
) -> EnrichedTrade:
    """
    planned_risk_rupees + r_multiple_plan: plan or SL only.

    Deprecated for CLOSED R(c): risk_per_trade_rupees_c + r_multiple_c here use
    *current* settings. P1C overlays fact_trades sticky R(c) in
    get_enriched_trades_and_summary for CLOSED + stable_trade_id.
    """
    holding_seconds: Optional[float] = None
    if trade.exit_time and trade.entry_time:
        try:
            et = datetime.fromisoformat(trade.entry_time.replace("Z", "+00:00"))
            xt = datetime.fromisoformat(trade.exit_time.replace("Z", "+00:00"))
            holding_seconds = (xt - et).total_seconds()
        except Exception:
            pass

    planned_risk_rupees: Optional[float] = None
    basis_plan: Optional[RBasisPlan] = None
    plan = plan_lookup.get(trade.id) if trade.id else None

    if plan is not None:
        if getattr(plan, "planned_risk_rupees", None) is not None and plan.planned_risk_rupees > 0:
            planned_risk_rupees = float(plan.planned_risk_rupees)
            basis_plan = "PLAN"
        else:
            sl = getattr(plan, "planned_sl", None)
            entry = trade.avg_entry_price
            qty = abs(trade.total_entry_qty or trade.net_quantity or 0)
            if sl is not None and entry is not None and qty > 0:
                if trade.direction == "LONG":
                    pr = abs(entry - float(sl)) * qty
                else:
                    pr = abs(float(sl) - entry) * qty
                if pr > 0:
                    planned_risk_rupees = pr
                    basis_plan = "INITIAL_SL"

    r_multiple_plan: Optional[float] = None
    if (
        trade.status == "CLOSED"
        and trade.realized_pnl is not None
        and planned_risk_rupees
        and planned_risk_rupees > 0
    ):
        r_multiple_plan = trade.realized_pnl / planned_risk_rupees

    risk_per_trade_rupees_c = get_risk_per_trade_rupees_c()
    r_multiple_c: Optional[float] = None
    if trade.status == "CLOSED" and trade.realized_pnl is not None and risk_per_trade_rupees_c > 0:
        r_multiple_c = trade.realized_pnl / risk_per_trade_rupees_c

    legacy_basis = basis_plan or "CAPITAL"
    legacy_r = r_multiple_c

    return EnrichedTrade(
        trade=trade,
        holding_time_seconds=holding_seconds,
        planned_risk_rupees=planned_risk_rupees,
        r_basis_plan=basis_plan,
        r_multiple_plan=r_multiple_plan,
        risk_per_trade_rupees_c=risk_per_trade_rupees_c,
        r_multiple_c=r_multiple_c,
        margin_base_rupees=None,
        risk_per_trade_rupees_m=None,
        r_multiple_m=None,
        planned_risk_amount=planned_risk_rupees,
        r_basis=legacy_basis,
        r_multiple=legacy_r,
        capital_base_rupees_c=None,
        risk_per_trade_pct_c=None,
    )


def compute_summary(closed_enriched: List[EnrichedTrade]) -> JournalSummary:
    """All R aggregates use r_multiple_c (R(c)) only."""
    n = len(closed_enriched)
    if n == 0:
        return JournalSummary(
            trades_count=0,
            total_pnl=0.0,
            total_R=0.0,
            total_R_c=0.0,
            win_rate=None,
            expectancy_R=None,
            max_drawdown_R=0.0,
            avg_win_R=None,
            avg_loss_R=None,
        )

    total_pnl = sum(t.trade.realized_pnl or 0 for t in closed_enriched)
    rc = [t.r_multiple_c or 0.0 for t in closed_enriched]
    total_R_c = sum(rc)
    wins = [t for t in closed_enriched if (t.trade.realized_pnl or 0) > 0]
    losses = [t for t in closed_enriched if (t.trade.realized_pnl or 0) <= 0]
    win_rate = len(wins) / n if n else None
    avg_win_R = (sum(t.r_multiple_c or 0 for t in wins) / len(wins)) if wins else None
    avg_loss_R = (sum(t.r_multiple_c or 0 for t in losses) / len(losses)) if losses else None
    if avg_win_R is not None and avg_loss_R is not None and win_rate is not None:
        expectancy_R = (win_rate * avg_win_R) - ((1 - win_rate) * avg_loss_R)
    else:
        expectancy_R = None

    sorted_by_exit = sorted(closed_enriched, key=lambda t: t.trade.exit_time or "")
    cum = 0.0
    peak = 0.0
    max_dd = 0.0
    for t in sorted_by_exit:
        cum += t.r_multiple_c or 0
        peak = max(peak, cum)
        max_dd = max(max_dd, peak - cum)
    return JournalSummary(
        trades_count=n,
        total_pnl=total_pnl,
        total_R=total_R_c,
        total_R_c=total_R_c,
        win_rate=win_rate,
        expectancy_R=expectancy_R,
        max_drawdown_R=max_dd,
        avg_win_R=avg_win_R,
        avg_loss_R=avg_loss_R,
    )


def get_enriched_trades_and_summary(
    date_from: Optional[str],
    date_to: Optional[str],
    status: Optional[str],
    symbol_contains: Optional[str],
    strategy: Optional[str] = None,
    invalidate_cache: bool = False,
) -> Tuple[List[EnrichedTrade], JournalSummary]:
    cache_key = _cache_key(date_from, date_to, status, symbol_contains, strategy)
    if not invalidate_cache and _cache_get(cache_key) is not None:
        cached = _cache_get(cache_key)
        try:
            import streamlit as _st

            _st.session_state.setdefault("v2_perf_report", {})["journal_enriched_cache_hit"] = True
        except Exception:
            pass
        return cached["enriched"], cached["summary"]

    _t0 = time.perf_counter()
    config = get_journal_config()
    _t_fetch = time.perf_counter()
    trades = fetch_trades(
        date_from=date_from,
        date_to=date_to,
        status=status,
        symbol_contains=symbol_contains,
        strategy=strategy,
        limit=2000,
    )
    try:
        from risk_dashboard.ui.v2.perf_instrumentation import record_query
        record_query(
            "journal.fetch_trades",
            (time.perf_counter() - _t_fetch) * 1000,
            len(trades),
        )
    except Exception:
        pass
    repo = JournalRepository()
    trade_ids = [t.id for t in trades if t.id is not None]
    try:
        plan_lookup = repo.get_plans_by_trade_ids(trade_ids)
    except AttributeError:
        plan_lookup = {}
    stable_ids = [t.stable_trade_id for t in trades if getattr(t, "stable_trade_id", None)]
    if stable_ids:
        try:
            by_stable = repo.get_plans_by_stable_trade_ids(stable_ids)
            for t in trades:
                if t.id is None:
                    continue
                if t.id not in plan_lookup and getattr(t, "stable_trade_id", None):
                    p = by_stable.get(t.stable_trade_id)
                    if p:
                        plan_lookup[t.id] = p
        except Exception:
            pass

    enriched = [enrich_trade(t, plan_lookup, config) for t in trades]
    try:
        from risk_dashboard.journal.fact_trades import (
            ensure_fact_trades_table,
            load_facts_by_stable_trade_ids,
            refresh_fact_trades,
        )
        from risk_dashboard.journal.db import get_journal_connection

        with get_journal_connection() as fc:
            ensure_fact_trades_table(fc)
            n = fc.execute("SELECT COUNT(*) AS c FROM fact_trades").fetchone()["c"]
        if n == 0:
            refresh_fact_trades()
        stids = list(
            {
                e.trade.stable_trade_id
                for e in enriched
                if e.trade.status == "CLOSED"
                and getattr(e.trade, "stable_trade_id", None)
            }
        )
        fact_map = load_facts_by_stable_trade_ids(stids)
        for e in enriched:
            if e.trade.status != "CLOSED" or not e.trade.stable_trade_id:
                continue
            f = fact_map.get(e.trade.stable_trade_id)
            if not f:
                continue
            rc = f.get("risk_per_trade_rupees_c")
            if rc is not None and float(rc) > 0:
                e.risk_per_trade_rupees_c = float(rc)
                e.capital_base_rupees_c = f.get("capital_base_rupees_c")
                e.risk_per_trade_pct_c = f.get("risk_per_trade_pct_c")
                if f.get("r_multiple_c") is not None:
                    e.r_multiple_c = float(f["r_multiple_c"])
                    e.r_multiple = e.r_multiple_c
    except Exception:
        pass
    closed = [e for e in enriched if e.trade.status == "CLOSED"]
    try:
        from risk_dashboard.journal.analytics_metrics import closed_range_summary_from_facts_or_enriched

        summary = closed_range_summary_from_facts_or_enriched(
            date_from, date_to, symbol_contains or "", status, closed
        )
    except Exception:
        summary = compute_summary(closed)
    _cache_set(cache_key, enriched, summary)
    try:
        from risk_dashboard.ui.v2.perf_instrumentation import record_query
        record_query(
            "journal.get_enriched_trades_and_summary_total",
            (time.perf_counter() - _t0) * 1000,
            len(enriched),
        )
    except Exception:
        pass
    logger.info(
        "V2_PERF get_enriched_trades_and_summary trades_count=%s",
        len(trades),
    )
    try:
        import streamlit as _st

        r = _st.session_state.setdefault("v2_perf_report", {})
        r["journal_enriched_cache_hit"] = False
        r["journal_enrich_trade_count"] = len(trades)
    except Exception:
        pass
    return enriched, summary


def _cache_key(
    date_from: Optional[str],
    date_to: Optional[str],
    status: Optional[str],
    symbol_contains: Optional[str],
    strategy: Optional[str],
) -> str:
    h = hashlib.sha256(
        json.dumps(
            [date_from, date_to, status, (symbol_contains or "").strip(), strategy],
            sort_keys=True,
        ).encode()
    ).hexdigest()[:16]
    return f"jv2_{h}"


_journal_cache: Dict[str, Dict[str, Any]] = {}


def _cache_get(key: str) -> Optional[Dict[str, Any]]:
    return _journal_cache.get(key)


def _cache_set(key: str, enriched: List[EnrichedTrade], summary: JournalSummary) -> None:
    _journal_cache[key] = {"enriched": enriched, "summary": summary}


def invalidate_journal_analytics_cache() -> None:
    global _journal_cache
    _journal_cache = {}
