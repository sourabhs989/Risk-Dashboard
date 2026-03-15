"""
Equity curve renderers. Plotly when installed; else Streamlit native charts (same data).
"""
from __future__ import annotations

from typing import Any, Optional, TYPE_CHECKING

import pandas as pd

from risk_dashboard.ui.widgets.margin_utilization import format_inr_indian

try:
    import plotly.graph_objects as go

    _HAS_PLOTLY = True
except ImportError:
    _HAS_PLOTLY = False
    go = None  # type: ignore

if TYPE_CHECKING:
    pass


def build_cumulative_pnl_equity_figure(df: pd.DataFrame) -> Any:
    """Plotly figure; None if plotly unavailable."""
    if not _HAS_PLOTLY or df is None or df.empty:
        return None
    x = df["date"]
    y = df["cumulative_pnl"]
    # Numeric customdata only — smaller WS payload; hover still shows full values
    rp = df["realized_pnl"].astype(float)
    cp = df["cumulative_pnl"].astype(float)
    custom = list(zip(rp, cp))
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=x,
            y=y,
            mode="lines",
            name="Cumulative PnL",
            line=dict(color="#60a5fa", width=2),
            customdata=custom,
            hovertemplate=(
                "<b>%{x|%Y-%m-%d}</b><br>"
                "Daily realized: ₹%{customdata[0]:,.0f}<br>"
                "Cumulative: ₹%{customdata[1]:,.0f}<extra></extra>"
            ),
        )
    )
    fig.update_layout(
        title=dict(text="Cumulative realized PnL (equity curve)", font=dict(size=16)),
        xaxis_title="Date",
        yaxis_title="₹ cumulative (in range)",
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(15,17,22,0.9)",
        font=dict(color="#d1d5db"),
        margin=dict(l=50, r=20, t=50, b=50),
        showlegend=False,
        hovermode="x unified",
    )
    return fig


def build_cumulative_r_equity_figure(df: pd.DataFrame) -> Any:
    """Plotly figure; None if plotly unavailable."""
    if not _HAS_PLOTLY or df is None or df.empty:
        return None
    x = df["date"]
    y = df["cumulative_r_c"]
    custom = list(zip(df["realized_r_c"], df["cumulative_r_c"]))
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=x,
            y=y,
            mode="lines",
            name="Cumulative R(c)",
            line=dict(color="#4ade80", width=2),
            customdata=custom,
            hovertemplate=(
                "<b>%{x|%Y-%m-%d}</b><br>"
                "Daily R(c): %{customdata[0]:.3f}<br>"
                "Cumulative R(c): %{customdata[1]:.3f}<extra></extra>"
            ),
        )
    )
    fig.update_layout(
        title=dict(
            text="Cumulative R(c) (normalized daily edge)",
            font=dict(size=16),
        ),
        xaxis_title="Date",
        yaxis_title="R(c) cumulative (in range)",
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(15,17,22,0.9)",
        font=dict(color="#d1d5db"),
        margin=dict(l=50, r=20, t=60, b=50),
        showlegend=False,
        hovermode="x unified",
    )
    return fig


def render_equity_curve_section(st: Any, df: pd.DataFrame) -> None:
    import time as _time

    if df is None or df.empty:
        st.info("No **daily_summary** rows in the selected date range.")
        return
    chart_df = df.set_index("date")
    if _HAS_PLOTLY:
        _tb = _time.perf_counter()
        f1 = build_cumulative_pnl_equity_figure(df)
        f2 = build_cumulative_r_equity_figure(df)
        st.session_state.setdefault("v2_perf_report", {})["plotly_build_figures_s"] = round(
            _time.perf_counter() - _tb, 4
        )
        if f1 is not None:
            st.plotly_chart(f1, use_container_width=True)
        if f2 is not None:
            st.plotly_chart(f2, use_container_width=True)
    else:
        st.caption("Install **plotly** for richer charts (`pip install plotly`). Using line charts below.")
        st.markdown("**Cumulative realized PnL**")
        st.line_chart(chart_df[["cumulative_pnl"]])
        st.markdown("**Cumulative R(c)**")
        st.line_chart(chart_df[["cumulative_r_c"]])
