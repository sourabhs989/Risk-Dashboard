"""
Equity curve — daily_summary only. Two cumulative modes:

1. Lifetime: cumsum over full history (then slice for display).
2. Range: cumsum over visible [From, To] rows only (resets at first visible day).

Debug: V2_EQUITY_DEBUG=1 → structured INFO logs.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List

import pandas as pd

logger = logging.getLogger(__name__)
_EQUITY_DEBUG = os.environ.get("V2_EQUITY_DEBUG", "").lower() in ("1", "true", "yes")

# --- Full history (lifetime) -------------------------------------------------


def build_full_history_equity_dataframe(all_rows: List[Dict[str, Any]]) -> pd.DataFrame:
    """
    Normalize full daily_summary history; lifetime cumulative on ALL rows sorted ASC.
    Columns: date, realized_pnl, realized_r_c, lifetime_cumulative_pnl, lifetime_cumulative_r_c,
             row_index_in_full_history, date_key (YYYY-MM-DD string for filter).
    """
    if not all_rows:
        return pd.DataFrame(
            columns=[
                "date",
                "date_key",
                "realized_pnl",
                "realized_r_c",
                "lifetime_cumulative_pnl",
                "lifetime_cumulative_r_c",
                "row_index_in_full_history",
            ]
        )
    df = pd.DataFrame(all_rows)
    df["date_key"] = df["date"].astype(str).str[:10]
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["date"]).sort_values("date")
    # Duplicate date keys: do not drop; flag via duplicate_date_count on bundle
    df["realized_pnl"] = pd.to_numeric(df["realized_pnl"], errors="coerce").fillna(0.0)
    df["realized_r_c"] = pd.to_numeric(df.get("realized_r_c"), errors="coerce").fillna(0.0)
    df["lifetime_cumulative_pnl"] = df["realized_pnl"].cumsum()
    df["lifetime_cumulative_r_c"] = df["realized_r_c"].cumsum()
    df = df.reset_index(drop=True)
    df["row_index_in_full_history"] = df.index
    return df


def slice_visible_equity_range(full_df: pd.DataFrame, date_from: str, date_to: str) -> pd.DataFrame:
    """Inclusive filter on date_key. Preserves order."""
    if full_df.empty:
        return full_df.copy()
    d0, d1 = date_from[:10], date_to[:10]
    m = (full_df["date_key"] >= d0) & (full_df["date_key"] <= d1)
    return full_df.loc[m].copy().reset_index(drop=True)


def add_range_cumulative_columns(visible_df: pd.DataFrame) -> pd.DataFrame:
    """Range cumsum on visible rows only (resets at first visible row)."""
    out = visible_df.copy()
    if out.empty:
        out["range_cumulative_pnl"] = pd.Series(dtype=float)
        out["range_cumulative_r_c"] = pd.Series(dtype=float)
        out["row_index_in_visible_range"] = pd.Series(dtype=int)
        return out
    out["range_cumulative_pnl"] = out["realized_pnl"].cumsum()
    out["range_cumulative_r_c"] = out["realized_r_c"].cumsum()
    out["row_index_in_visible_range"] = range(len(out))
    return out


@dataclass
class EquityCurveBundle:
    """Visible slice + metadata. visible_df = chart/KPI source."""

    visible_df: pd.DataFrame
    full_history_df: pd.DataFrame
    date_from: str
    date_to: str
    visible_days_count: int
    range_sum_realized_pnl: float
    range_sum_realized_r_c: float
    first_visible_lifetime_pnl: float
    last_visible_lifetime_pnl: float
    first_visible_lifetime_r_c: float
    last_visible_lifetime_r_c: float
    first_visible_range_pnl: float
    last_visible_range_pnl: float
    first_visible_range_r_c: float
    last_visible_range_r_c: float
    total_history_days_count: int
    total_history_sum_pnl: float
    total_history_sum_r_c: float
    duplicate_date_count: int
    empty_range: bool
    visible_filter_inclusive: bool = True
    range_cumsum_mode: str = "visible_only"
    lifetime_cumsum_mode: str = "full_history_then_slice"
    range_end_equals_visible_sum_pnl: bool = False
    range_end_equals_visible_sum_r_c: bool = False
    full_end_equals_history_sum_pnl: bool = False
    full_end_equals_history_sum_r_c: bool = False
    # Back-compat aliases for performance_tab metrics
    n_days: int = 0
    sum_realized_pnl: float = 0.0
    sum_realized_r_c: float = 0.0
    final_cumulative_pnl: float = 0.0
    final_cumulative_r_c: float = 0.0
    reconciled_pnl: bool = False
    reconciled_r: bool = False
    df: pd.DataFrame = field(default_factory=pd.DataFrame)  # alias visible_df for old code

    def __post_init__(self) -> None:
        object.__setattr__(self, "df", self.visible_df)


def build_equity_curve_bundle(
    all_daily_summary_rows: List[Dict[str, Any]],
    date_from: str,
    date_to: str,
) -> EquityCurveBundle:
    full_df = build_full_history_equity_dataframe(all_daily_summary_rows)
    dup = 0
    if not full_df.empty:
        dup = int(len(full_df) - full_df["date_key"].nunique())
        if dup and _EQUITY_DEBUG:
            logger.warning("V2_EQUITY_DEBUG duplicate date_key rows in full history: %s", dup)

    total_hist = len(full_df)
    sum_hist_pnl = float(full_df["realized_pnl"].sum()) if total_hist else 0.0
    sum_hist_r = float(full_df["realized_r_c"].sum()) if total_hist else 0.0
    final_life_pnl = float(full_df["lifetime_cumulative_pnl"].iloc[-1]) if total_hist else 0.0
    final_life_r = float(full_df["lifetime_cumulative_r_c"].iloc[-1]) if total_hist else 0.0

    vis = slice_visible_equity_range(full_df, date_from, date_to)
    vis = add_range_cumulative_columns(vis)
    empty = vis.empty
    n_vis = len(vis)

    range_sum_pnl = float(vis["realized_pnl"].sum()) if n_vis else 0.0
    range_sum_r = float(vis["realized_r_c"].sum()) if n_vis else 0.0
    last_range_pnl = float(vis["range_cumulative_pnl"].iloc[-1]) if n_vis else 0.0
    last_range_r = float(vis["range_cumulative_r_c"].iloc[-1]) if n_vis else 0.0
    first_life_pnl = float(vis["lifetime_cumulative_pnl"].iloc[0]) if n_vis else 0.0
    last_life_pnl = float(vis["lifetime_cumulative_pnl"].iloc[-1]) if n_vis else 0.0
    first_life_r = float(vis["lifetime_cumulative_r_c"].iloc[0]) if n_vis else 0.0
    last_life_r = float(vis["lifetime_cumulative_r_c"].iloc[-1]) if n_vis else 0.0
    first_range_pnl = float(vis["range_cumulative_pnl"].iloc[0]) if n_vis else 0.0
    first_range_r = float(vis["range_cumulative_r_c"].iloc[0]) if n_vis else 0.0

    ok_range_pnl = empty or abs(last_range_pnl - range_sum_pnl) < 1e-3
    ok_range_r = empty or abs(last_range_r - range_sum_r) < 1e-5
    ok_full_pnl = total_hist == 0 or abs(final_life_pnl - sum_hist_pnl) < 1e-3
    ok_full_r = total_hist == 0 or abs(final_life_r - sum_hist_r) < 1e-5

    if _EQUITY_DEBUG:
        payload = {
            "date_from": date_from[:10],
            "date_to": date_to[:10],
            "previous_behavior": "range_local_only",
            "current_behavior": "lifetime_plus_range",
            "total_history_rows": total_hist,
            "total_history_min_date": full_df["date_key"].iloc[0] if total_hist else None,
            "total_history_max_date": full_df["date_key"].iloc[-1] if total_hist else None,
            "total_history_sum_realized_pnl": round(sum_hist_pnl, 2),
            "total_history_sum_realized_r_c": round(sum_hist_r, 6),
            "final_lifetime_cumulative_pnl": round(final_life_pnl, 2),
            "final_lifetime_cumulative_r_c": round(final_life_r, 6),
            "visible_rows": n_vis,
            "visible_min_date": vis["date_key"].iloc[0] if n_vis else None,
            "visible_max_date": vis["date_key"].iloc[-1] if n_vis else None,
            "range_sum_realized_pnl": round(range_sum_pnl, 2),
            "range_sum_realized_r_c": round(range_sum_r, 6),
            "first_visible_lifetime_pnl": round(first_life_pnl, 2),
            "last_visible_lifetime_pnl": round(last_life_pnl, 2),
            "first_visible_range_pnl": round(first_range_pnl, 2),
            "last_visible_range_pnl": round(last_range_pnl, 2),
            "first_10_visible_dates": vis["date_key"].head(10).tolist(),
            "last_10_visible_dates": vis["date_key"].tail(10).tolist(),
            "range_end_equals_visible_sum_pnl": ok_range_pnl,
            "range_end_equals_visible_sum_r_c": ok_range_r,
            "full_end_equals_history_sum_pnl": ok_full_pnl,
            "full_end_equals_history_sum_r_c": ok_full_r,
            "duplicate_date_count": dup,
            "empty_range": empty,
        }
        logger.info("V2_EQUITY_DEBUG %s", json.dumps(payload, indent=2))

    return EquityCurveBundle(
        visible_df=vis,
        full_history_df=full_df,
        date_from=date_from[:10],
        date_to=date_to[:10],
        visible_days_count=n_vis,
        range_sum_realized_pnl=range_sum_pnl,
        range_sum_realized_r_c=range_sum_r,
        first_visible_lifetime_pnl=first_life_pnl,
        last_visible_lifetime_pnl=last_life_pnl,
        first_visible_lifetime_r_c=first_life_r,
        last_visible_lifetime_r_c=last_life_r,
        first_visible_range_pnl=first_range_pnl,
        last_visible_range_pnl=last_range_pnl,
        first_visible_range_r_c=first_range_r,
        last_visible_range_r_c=last_range_r,
        total_history_days_count=total_hist,
        total_history_sum_pnl=sum_hist_pnl,
        total_history_sum_r_c=sum_hist_r,
        duplicate_date_count=dup,
        empty_range=empty,
        range_end_equals_visible_sum_pnl=ok_range_pnl,
        range_end_equals_visible_sum_r_c=ok_range_r,
        full_end_equals_history_sum_pnl=ok_full_pnl,
        full_end_equals_history_sum_r_c=ok_full_r,
        n_days=n_vis,
        sum_realized_pnl=range_sum_pnl,
        sum_realized_r_c=range_sum_r,
        final_cumulative_pnl=last_range_pnl,
        final_cumulative_r_c=last_range_r,
        reconciled_pnl=ok_range_pnl,
        reconciled_r=ok_range_r,
    )


def equity_curve_dataframe_from_rows(rows: list) -> pd.DataFrame:
    """Backward compat: range-local only (tests)."""
    if not rows:
        return pd.DataFrame(
            columns=["date", "realized_pnl", "realized_r_c", "cumulative_pnl", "cumulative_r_c"]
        )
    df = pd.DataFrame(rows)
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["date"]).sort_values("date")
    df["realized_pnl"] = pd.to_numeric(df["realized_pnl"], errors="coerce").fillna(0.0)
    df["realized_r_c"] = pd.to_numeric(df.get("realized_r_c"), errors="coerce").fillna(0.0)
    df["cumulative_pnl"] = df["realized_pnl"].cumsum()
    df["cumulative_r_c"] = df["realized_r_c"].cumsum()
    return df[
        ["date", "realized_pnl", "realized_r_c", "cumulative_pnl", "cumulative_r_c"]
    ].reset_index(drop=True)


def get_equity_curve_data(date_from: str, date_to: str) -> pd.DataFrame:
    """DB-backed visible slice with range cumulative (tests)."""
    from risk_dashboard.storage.daily_summary import get_all_daily_summary_rows

    all_rows = get_all_daily_summary_rows()
    b = build_equity_curve_bundle(all_rows, date_from, date_to)
    if b.visible_df.empty:
        return pd.DataFrame()
    out = b.visible_df[
        [
            "date",
            "realized_pnl",
            "realized_r_c",
            "range_cumulative_pnl",
            "range_cumulative_r_c",
        ]
    ].copy()
    out = out.rename(
        columns={
            "range_cumulative_pnl": "cumulative_pnl",
            "range_cumulative_r_c": "cumulative_r_c",
        }
    )
    return out

