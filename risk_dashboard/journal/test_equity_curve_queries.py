"""Lightweight reconciliation tests for equity curve query (daily_summary slice)."""
from __future__ import annotations

import pandas as pd

from risk_dashboard.journal.equity_curve_queries import get_equity_curve_data


def test_equity_curve_cumulative_matches_sum():
    # Uses whatever DB exists; skip if empty range
    df = get_equity_curve_data("2000-01-01", "2099-12-31")
    if df.empty:
        return
    assert len(df) >= 1
    assert abs(df["cumulative_pnl"].iloc[-1] - df["realized_pnl"].sum()) < 1e-6
    assert abs(df["cumulative_r_c"].iloc[-1] - df["realized_r_c"].sum()) < 1e-6
    assert df["date"].is_monotonic_increasing


def test_equity_curve_filtered_range_cumulative_is_local():
    df = get_equity_curve_data("2000-01-01", "2099-12-31")
    if len(df) < 2:
        return
    # second row date
    d1 = df["date"].iloc[0].strftime("%Y-%m-%d")
    d2 = df["date"].iloc[1].strftime("%Y-%m-%d")
    sub = get_equity_curve_data(d2, d2)
    if not sub.empty:
        assert abs(sub["cumulative_pnl"].iloc[-1] - sub["realized_pnl"].sum()) < 1e-6
        assert sub["cumulative_pnl"].iloc[0] == sub["realized_pnl"].iloc[0]
