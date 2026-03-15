"""
Equity Curve widget — lifetime + range cumulative (daily_summary only).
"""
from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from risk_dashboard.journal.equity_curve_queries import EquityCurveBundle
from risk_dashboard.ui.v2.dashboard_widget import render_dashboard_widget

try:
    import plotly.graph_objects as go

    _HAS_PLOTLY = True
except ImportError:
    _HAS_PLOTLY = False
    go = None  # type: ignore


def _fig_pnl_dual(df: pd.DataFrame) -> Any:
    if not _HAS_PLOTLY or df is None or df.empty:
        return None
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=df["date"],
            y=df["lifetime_cumulative_pnl"],
            name="Lifetime PnL",
            mode="lines",
            line=dict(color="#93c5fd", width=2),
            customdata=list(
                zip(
                    df["realized_pnl"].astype(float),
                    df["lifetime_cumulative_pnl"].astype(float),
                    df["range_cumulative_pnl"].astype(float),
                )
            ),
            hovertemplate=(
                "<b>%{x|%Y-%m-%d}</b><br>"
                "Daily realized: ₹%{customdata[0]:,.0f}<br>"
                "Lifetime cumulative: ₹%{customdata[1]:,.0f}<br>"
                "Range cumulative: ₹%{customdata[2]:,.0f}<extra></extra>"
            ),
        )
    )
    fig.add_trace(
        go.Scatter(
            x=df["date"],
            y=df["range_cumulative_pnl"],
            name="Range PnL",
            mode="lines",
            line=dict(color="#f472b6", width=2, dash="dot"),
            customdata=list(
                zip(
                    df["realized_pnl"].astype(float),
                    df["lifetime_cumulative_pnl"].astype(float),
                    df["range_cumulative_pnl"].astype(float),
                )
            ),
            hovertemplate=(
                "<b>%{x|%Y-%m-%d}</b><br>"
                "Daily realized: ₹%{customdata[0]:,.0f}<br>"
                "Lifetime cumulative: ₹%{customdata[1]:,.0f}<br>"
                "Range cumulative: ₹%{customdata[2]:,.0f}<extra></extra>"
            ),
        )
    )
    fig.update_layout(
        title=dict(text="PnL: lifetime vs range (₹)", font=dict(size=12)),
        margin=dict(l=44, r=12, t=36, b=40),
        height=300,
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0.25)",
        font=dict(color="#9ca3af", size=11),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
        yaxis_title="₹",
        showlegend=True,
    )
    return fig


def _fig_r_dual(df: pd.DataFrame) -> Any:
    if not _HAS_PLOTLY or df is None or df.empty:
        return None
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=df["date"],
            y=df["lifetime_cumulative_r_c"],
            name="Lifetime R(c)",
            mode="lines",
            line=dict(color="#4ade80", width=2),
            customdata=list(
                zip(
                    df["realized_r_c"].astype(float),
                    df["lifetime_cumulative_r_c"].astype(float),
                    df["range_cumulative_r_c"].astype(float),
                )
            ),
            hovertemplate=(
                "<b>%{x|%Y-%m-%d}</b><br>"
                "Daily R(c): %{customdata[0]:.3f}<br>"
                "Lifetime cumulative R(c): %{customdata[1]:.3f}<br>"
                "Range cumulative R(c): %{customdata[2]:.3f}<extra></extra>"
            ),
        )
    )
    fig.add_trace(
        go.Scatter(
            x=df["date"],
            y=df["range_cumulative_r_c"],
            name="Range R(c)",
            mode="lines",
            line=dict(color="#fbbf24", width=2, dash="dot"),
            customdata=list(
                zip(
                    df["realized_r_c"].astype(float),
                    df["lifetime_cumulative_r_c"].astype(float),
                    df["range_cumulative_r_c"].astype(float),
                )
            ),
            hovertemplate=(
                "<b>%{x|%Y-%m-%d}</b><br>"
                "Daily R(c): %{customdata[0]:.3f}<br>"
                "Lifetime cumulative R(c): %{customdata[1]:.3f}<br>"
                "Range cumulative R(c): %{customdata[2]:.3f}<extra></extra>"
            ),
        )
    )
    fig.update_layout(
        title=dict(text="R(c): lifetime vs range", font=dict(size=12)),
        margin=dict(l=44, r=12, t=36, b=40),
        height=280,
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0.25)",
        font=dict(color="#9ca3af", size=11),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
        showlegend=True,
    )
    return fig


def render_equity_curve_widget(
    st_module: Any,
    bundle: EquityCurveBundle,
    *,
    perf_report: bool = True,
) -> None:
    def _controls_html() -> str:
        return '<span style="font-size:0.72rem;color:#6b7280;">Range = tab From/To (inclusive)</span>'

    context = [
        "Source: daily_summary",
        "Lifetime = cumsum from first history row",
        "Range = cumsum within visible dates only",
        f"Visible: {bundle.date_from} → {bundle.date_to}",
    ]
    if bundle.empty_range:
        foot = "No daily_summary rows in this range."
    else:
        foot = (
            f"<b>Range</b> Σ PnL ₹{bundle.range_sum_realized_pnl:,.0f} · "
            f"end range cumulative PnL ₹{bundle.last_visible_range_pnl:,.0f} · "
            f"Σ R(c) {bundle.range_sum_realized_r_c:+.2f} · end range R(c) {bundle.last_visible_range_r_c:+.2f}<br/>"
            f"<b>Lifetime at visible window</b> · first day: PnL ₹{bundle.first_visible_lifetime_pnl:,.0f} "
            f"→ last day: ₹{bundle.last_visible_lifetime_pnl:,.0f} · "
            f"R(c) {bundle.first_visible_lifetime_r_c:+.2f} → {bundle.last_visible_lifetime_r_c:+.2f}<br/>"
            f"<span style='opacity:0.85'>History {bundle.total_history_days_count} days · "
            f"duplicate date rows flagged: {bundle.duplicate_date_count}</span>"
        )

    def body() -> None:
        if bundle.empty_range:
            st_module.info("No rows in selected range.")
            return
        dfp = bundle.visible_df
        if _HAS_PLOTLY:
            f1 = _fig_pnl_dual(dfp)
            f2 = _fig_r_dual(dfp)
            if f1:
                st_module.plotly_chart(f1, use_container_width=True)
            if f2:
                st_module.plotly_chart(f2, use_container_width=True)
        else:
            st_module.caption("Install plotly for dual traces.")
            st_module.line_chart(dfp.set_index("date")[["lifetime_cumulative_pnl", "range_cumulative_pnl"]])
            st_module.line_chart(dfp.set_index("date")[["lifetime_cumulative_r_c", "range_cumulative_r_c"]])

    render_dashboard_widget(
        st_module,
        title="Equity curve",
        subtitle="Lifetime trajectory vs contribution inside the selected window",
        badges=["daily_summary"],
        context_lines=context,
        header_right_html=_controls_html(),
        body=body,
        footer_html=foot,
    )

    if perf_report:
        st_module.session_state.setdefault("v2_perf_report", {})["equity_reconciliation_ok"] = (
            bundle.range_end_equals_visible_sum_pnl and bundle.range_end_equals_visible_sum_r_c
        )

