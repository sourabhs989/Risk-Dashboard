"""
Performance tab: daily_summary analytics. Page-level date range; Equity widget on framework.
"""
from __future__ import annotations

from datetime import date

import streamlit as st

from risk_dashboard.journal.analytics_queries import get_all_daily_summary_rows
from risk_dashboard.journal.equity_curve_queries import build_equity_curve_bundle
from risk_dashboard.storage.daily_summary import daily_metrics_from_rows
from risk_dashboard.ui.widgets.equity_curve_widget import render_equity_curve_widget

PERF_DATE_FROM = "perf_v2_date_from"
PERF_DATE_TO = "perf_v2_date_to"


def render_performance_tab() -> None:
    import time as _time

    st.markdown("## Performance")
    st.caption(
        "Daily realized from **daily_summary** (IST). "
        "Same calendar grain as Journal closed trades. Refresh facts: Journal → Analytics facts."
    )

    _t0 = _time.perf_counter()
    all_rows = get_all_daily_summary_rows()
    st.session_state.setdefault("v2_perf_report", {})["perf_get_all_daily_summary_s"] = round(
        _time.perf_counter() - _t0, 4
    )
    if not all_rows:
        st.info("No **daily_summary** rows yet. Run Journal → **Refresh fact_trades + daily_summary**.")
        return

    import pandas as pd

    bounds = pd.DataFrame(all_rows)
    d_min = bounds["date"].min()[:10]
    d_max = bounds["date"].max()[:10]

    # Page-level range (single strip; Equity + headline metrics use same scope)
    if PERF_DATE_FROM not in st.session_state:
        st.session_state[PERF_DATE_FROM] = d_min
    if PERF_DATE_TO not in st.session_state:
        st.session_state[PERF_DATE_TO] = d_max
    c0, c1, c2 = st.columns([1, 1, 2])
    with c0:
        date_from = st.date_input(
            "From",
            value=date.fromisoformat(st.session_state[PERF_DATE_FROM]),
            min_value=date.fromisoformat(d_min),
            max_value=date.fromisoformat(d_max),
            key="perf_page_from",
        )
    with c1:
        date_to = st.date_input(
            "To",
            value=date.fromisoformat(st.session_state[PERF_DATE_TO]),
            min_value=date.fromisoformat(d_min),
            max_value=date.fromisoformat(d_max),
            key="perf_page_to",
        )
    st.session_state[PERF_DATE_FROM] = date_from.isoformat()
    st.session_state[PERF_DATE_TO] = date_to.isoformat()
    if date_from > date_to:
        st.warning("From ≤ To.")
        return

    d0, d1 = date_from.isoformat()[:10], date_to.isoformat()[:10]

    bundle = build_equity_curve_bundle(all_rows, d0, d1)
    render_equity_curve_widget(st, bundle)
    r1, r2, r3 = st.columns(3)
    with r1:
        st.metric("Range Σ realized (daily_summary)", f"₹{bundle.sum_realized_pnl:,.0f}")
    with r2:
        st.metric("Range days with data", str(bundle.n_days))
    with r3:
        st.metric("Range Σ R(c)", f"{bundle.sum_realized_r_c:+.2f}")

    st.divider()
    st.markdown("### Headline metrics (full history)")
    df = pd.DataFrame(all_rows)
    df["date"] = pd.to_datetime(df["date"])
    m = daily_metrics_from_rows(all_rows)

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.metric("Best day (₹)", f"{m['best_day_pnl']:,.0f}" if m["best_day_pnl"] is not None else "—")
    with c2:
        st.metric("Worst day (₹)", f"{m['worst_day_pnl']:,.0f}" if m["worst_day_pnl"] is not None else "—")
    with c3:
        st.metric("Cumulative PnL (₹)", f"{m['cumulative_pnl']:,.0f}")
    with c4:
        st.metric("Max drawdown (₹)", f"{m['max_drawdown_pnl']:,.0f}")

    st.markdown("**Daily realized PnL** (full series)")
    st.bar_chart(df.set_index("date")[["realized_pnl"]])
    if "realized_r_c" in df.columns:
        st.markdown("**Daily realized R(c)**")
        st.line_chart(df.set_index("date")[["realized_r_c"]])
    st.markdown("**Cumulative PnL (full history)**")
    df["cum_pnl"] = df["realized_pnl"].cumsum()
    st.line_chart(df.set_index("date")[["cum_pnl"]])
    st.caption(f"Days in daily_summary: {m['days_count']}")
