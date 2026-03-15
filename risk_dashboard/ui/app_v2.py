"""
V2 Dashboard entry point.
Four tabs: Control Center (default), Journal, Performance, Settings.
Run: streamlit run risk_dashboard.ui.app_v2
"""
from __future__ import annotations

import json
import sys
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)

from risk_dashboard.storage.store import init_default_config
from risk_dashboard.kite_auth import clear_kite_client_cache, ensure_kite
from risk_dashboard.journal.dashboard_sync import run_dashboard_trade_sync

# Initialize default config on first load
SAVE_BUTTON_DISABLE_SEC = 2
if "config_initialized" not in st.session_state:
    init_default_config()
    st.session_state.config_initialized = True

st.set_page_config(page_title="Risk Dashboard V2", layout="wide", initial_sidebar_state="collapsed")

# Reset perf counters each full rerun (diagnostics; compare terminal logs + expander below)
st.session_state["v2_perf_report"] = {}
st.session_state["v2_perf_exposure_call_index"] = 0

from risk_dashboard.ui.v2.perf_instrumentation import (
    finalize_query_trace,
    mark,
    script_start,
    total_rerun_s,
)

script_start()
mark("01_script_after_session_reset", st)

# Dark theme: subtle override for V2 (professional trading look)
st.markdown(
    """
    <style>
    /* V2: dark, clear hierarchy, subtle borders */
    .stApp { background-color: #0f1116; }
    [data-testid="stHeader"] { background: rgba(15, 17, 22, 0.9); }
    h1, h2, h3 { color: #e5e7eb; }
    p, span, div { color: #d1d5db; }
    .stMarkdown { color: #d1d5db; }
    [data-testid="stVerticalBlock"] > div { color: #d1d5db; }
    </style>
    """,
    unsafe_allow_html=True,
)

# Top bar: Refresh and Save (icon only) on the right, same row as tabs
_bar_spacer, _bar_buttons = st.columns([5, 1])
with _bar_buttons:
    _ref_col, _save_col = st.columns(2)
    with _ref_col:
        if st.button("🔄", key="v2_global_refresh", help="Refresh"):
            try:
                kite = ensure_kite()
                run_dashboard_trade_sync(kite)
            except Exception:
                pass
            if "last_exposure_result" in st.session_state:
                del st.session_state["last_exposure_result"]
            st.session_state["last_exposure_fetch_ts"] = 0.0
            clear_kite_client_cache()
            st.session_state.v2_last_trade_sync_at = time.time()
            st.session_state.v2_force_trade_sync = False
            st.rerun()
    with _save_col:
        _save_disabled = False
        if "v2_save_pressed_at" in st.session_state:
            try:
                pressed = st.session_state["v2_save_pressed_at"]
                if (datetime.now(timezone.utc) - pressed).total_seconds() < SAVE_BUTTON_DISABLE_SEC:
                    _save_disabled = True
            except Exception:
                pass
        if st.button("💾", key="v2_global_save", help="Save snapshot for today", disabled=_save_disabled):
            st.session_state["v2_do_save"] = True
            st.rerun()

# Top-level V2 tabs (visible on all V2 pages)
tab_control, tab_journal, tab_performance, tab_settings = st.tabs([
    "Control Center",
    "Journal",
    "Performance",
    "Settings",
])

with tab_control:
    mark("02_before_control_center", st)
    from risk_dashboard.ui.v2.control_center import render_control_center
    render_control_center()
    mark("03_after_control_center", st)

with tab_journal:
    mark("04_before_journal", st)
    from risk_dashboard.ui.v2.journal_v2 import render_journal_v2
    render_journal_v2()
    mark("05_after_journal", st)

with tab_performance:
    mark("06_before_performance", st)
    from risk_dashboard.ui.v2.performance_tab import render_performance_tab
    render_performance_tab()
    mark("07_after_performance", st)

with tab_settings:
    mark("08_before_settings", st)
    from risk_dashboard.storage.store import get_config, set_config
    from risk_dashboard.analytics_settings import (
        get_effective_capital_base_rupees,
        get_effective_risk_per_trade_pct,
    )
    st.subheader("Settings")
    st.markdown("**Expiry reconciliation** (monthly-style symbols, e.g. NIFTY26FEB25700CE)")
    weekday = get_config("expiry_reconciliation", "monthly_expiry_weekday", "Tuesday")
    weekdays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    idx = weekdays.index(weekday) if weekday in weekdays else 1
    new_weekday = st.selectbox("Monthly expiry weekday", weekdays, index=idx, key="settings_expiry_weekday")
    if new_weekday != weekday:
        set_config("expiry_reconciliation", "monthly_expiry_weekday", new_weekday)
        st.success("Saved.")
    rule = get_config("expiry_reconciliation", "monthly_expiry_rule", True)
    new_rule = st.checkbox("Use last weekday of month for monthly expiry", value=bool(rule), key="settings_expiry_rule")
    if new_rule != rule:
        set_config("expiry_reconciliation", "monthly_expiry_rule", new_rule)
        st.success("Saved.")
    st.caption("Weekly-style symbols (e.g. NIFTY2621725400CE) use embedded date; monthly use last selected weekday of month.")

    st.divider()
    st.markdown("**Analytics & risk (R(c))** — capital base and risk % drive Daily R, journal totals, and per-trade R(c).")
    st.caption(
        "Stored as `analytics.capital_base_rupees` and `analytics.risk_per_trade_pct`. "
        "If unset, journal / open_exposure fallbacks apply (see P1A_METRIC_CONTRACT.md)."
    )
    cap = float(get_config("analytics", "capital_base_rupees") or get_effective_capital_base_rupees())
    pct = float(get_config("analytics", "risk_per_trade_pct") or get_effective_risk_per_trade_pct())

    new_cap = st.number_input(
        "Capital base (₹)",
        min_value=1000.0,
        value=max(1000.0, cap),
        step=50000.0,
        key="settings_analytics_capital",
        help="1R in ₹ = this × (risk % / 100). Used for Daily R and journal R(c) aggregates.",
    )
    new_pct = st.number_input(
        "Risk per trade (%)",
        min_value=0.01,
        max_value=100.0,
        value=max(0.01, pct),
        step=0.1,
        format="%.2f",
        key="settings_analytics_risk_pct",
        help="Percent of capital base per 1R (e.g. 1.0 = 1%).",
    )
    if st.button("Save analytics settings", key="settings_analytics_save"):
        set_config(
            "analytics",
            "capital_base_rupees",
            new_cap,
            description="P1A: Capital base (₹) for R(c) and daily R",
        )
        set_config(
            "analytics",
            "risk_per_trade_pct",
            new_pct,
            description="P1A: Risk per trade % of capital_base for R(c)",
        )
        # Mirror so legacy journal paths stay aligned
        set_config("journal", "manual_capital_value", new_cap)
        set_config("journal", "risk_per_trade_pct", new_pct)
        st.success("Saved. Daily R and journal R(c) use these values.")
        st.rerun()

mark("09_after_settings", st)
st.session_state["v2_perf_report"]["instr_total_rerun_s"] = round(total_rerun_s(), 3)
finalize_query_trace(st)
mark("10_script_end_python", st)

# --- V2 perf timings (last full rerun): terminal = V2_PERF logs; bottom expander = same dict ---
_report = st.session_state.get("v2_perf_report") or {}
if _report:
    with st.expander("⏱ Performance timings (last run)", expanded=False):
        st.code(json.dumps(dict(sorted(_report.items())), indent=2), language="json")
        st.caption(
            "Largest *_s = bottleneck. **instr_*** = wall time since script start. "
            "All tabs run every rerun (Streamlit). trade_sync_* when sync ran. "
            "Browser wait = Python time + WebSocket payload (Plotly/tables)."
        )
