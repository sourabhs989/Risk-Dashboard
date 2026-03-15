"""
V2 Control Center data helpers: daily PnL, daily R, consecutive losses, etc.
Minimal logic; uses existing journal and config.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, List, Optional

from risk_dashboard.analytics_settings import (
    get_effective_capital_base_rupees,
    get_risk_per_trade_rupees_c,
)
from risk_dashboard.ui.v2.config import DAILY_LOSS_LIMIT_R
from risk_dashboard.storage.store import get_config


@dataclass
class TodayTradingSummary:
    """Aggregates for trades closed today."""
    trades_closed_today: int
    wins_today: int
    losses_today: int
    daily_realized_pnl: float
    daily_R: float  # R(c): daily_pnl / risk_per_trade_rupees_c
    consecutive_losses: int
    risk_per_trade_amount: float  # = risk_per_trade_rupees_c
    risk_capital: float  # effective capital base (display)


def get_risk_capital() -> float:
    """Effective capital base for display; open_exposure still used for exposure % elsewhere."""
    return get_effective_capital_base_rupees()


def get_risk_per_trade_amount() -> float:
    """1R rupees R(c): shared analytics capital × risk % (no hardcoded 1%)."""
    return get_risk_per_trade_rupees_c()


def get_trades_closed_today() -> List[Any]:
    """Trades with status CLOSED and exit_time date = today. Ordered by exit_time desc."""
    try:
        import time as _time
        import streamlit as _st
        from risk_dashboard.journal.repository import JournalRepository
        _t0 = _time.perf_counter()
        today = date.today().isoformat()
        repo = JournalRepository()
        trades = repo.get_trades(from_date=today, to_date=today, limit=500)
        _st.session_state.setdefault("v2_perf_report", {})["db_get_trades_closed_today_s"] = round(
            _time.perf_counter() - _t0, 4
        )
        closed = [t for t in trades if t.status == "CLOSED" and t.exit_time and t.exit_time[:10] == today]
        # Sort by exit_time desc (most recent first) for consecutive loss count
        closed.sort(key=lambda t: t.exit_time or "", reverse=True)
        return closed
    except Exception:
        return []


def compute_today_summary() -> TodayTradingSummary:
    """Daily realized PnL, daily R, wins/losses, consecutive losses."""
    risk_capital = get_risk_capital()
    risk_per_trade = get_risk_per_trade_amount()
    closed = get_trades_closed_today()

    daily_pnl = 0.0
    wins = 0
    losses = 0
    for t in closed:
        pnl = t.realized_pnl if t.realized_pnl is not None else 0.0
        daily_pnl += pnl
        if pnl > 0:
            wins += 1
        else:
            losses += 1

    daily_R = (daily_pnl / risk_per_trade) if risk_per_trade > 0 else 0.0

    # Consecutive losses from most recent trade backwards
    consecutive = 0
    for t in closed:
        pnl = t.realized_pnl if t.realized_pnl is not None else 0.0
        if pnl <= 0:
            consecutive += 1
        else:
            break

    return TodayTradingSummary(
        trades_closed_today=len(closed),
        wins_today=wins,
        losses_today=losses,
        daily_realized_pnl=daily_pnl,
        daily_R=daily_R,
        consecutive_losses=consecutive,
        risk_per_trade_amount=risk_per_trade,
        risk_capital=risk_capital,
    )
