import sys
import logging
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st

# Configure logging: console handler for visibility
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)]
)

from risk_dashboard.kite_auth import ensure_kite
from risk_dashboard.broker.kite_client import fetch_margins
from risk_dashboard.broker.kite_normalize import margin_dashboard_view
from risk_dashboard.ui.widgets.margin_utilization import (
    MarginWidgetData,
    render_margin_utilization_widget,
)
from risk_dashboard.ui.widgets.open_exposure import (
    render_open_exposure_kpi,
    render_positions_without_sl,
    render_positions_table,
)
from risk_dashboard.storage.store import get_config, init_default_config

# Initialize default config on first load
if "config_initialized" not in st.session_state:
    init_default_config()
    st.session_state.config_initialized = True

st.set_page_config(page_title="Risk Dashboard", layout="wide")

# --- Sidebar: Navigation ---
st.sidebar.title("Risk Dashboard")
page = st.sidebar.radio(
    "Page",
    ["Risk Dashboard", "Journal"],
    key="main_nav",
)

# When Journal is selected, render journal and stop
if page == "Journal":
    try:
        from risk_dashboard.ui.pages.journal import render_journal_page
        render_journal_page()
    except Exception as e:
        st.error("Journal page error")
        st.exception(e)
    st.stop()

# --- Risk Dashboard page below ---
# Auto-refresh every 5 minutes (no full browser reload; soft rerun only)
REFRESH_INTERVAL_MS = 5 * 60 * 1000  # 5 minutes
try:
    from streamlit_autorefresh import st_autorefresh
    st_autorefresh(interval=REFRESH_INTERVAL_MS, key="risk_dashboard_autorefresh")
except Exception:
    pass  # If component unavailable, no auto-refresh

# Single refresh button in sidebar
if st.sidebar.button("🔄 Refresh", type="primary", use_container_width=True):
    # Clear session state to force fresh data fetch
    if "last_exposure_result" in st.session_state:
        del st.session_state.last_exposure_result
    if "last_exposure_timestamp" in st.session_state:
        del st.session_state.last_exposure_timestamp
    st.rerun()

# Get last updated timestamp from exposure result
from risk_dashboard.ui.widgets.open_exposure import get_exposure_result
from datetime import datetime
result = get_exposure_result()
if result:
    try:
        timestamp = datetime.fromisoformat(result.as_of_utc.replace('Z', '+00:00'))
        last_update_str = timestamp.strftime("%Y-%m-%d %H:%M:%S UTC")
    except Exception:
        last_update_str = result.as_of_utc
    st.sidebar.caption(f"Last updated: {last_update_str}")

# --- Fetch data ---
try:
    kite = ensure_kite()
except RuntimeError as e:
    # Show friendly error message
    st.error("🔐 **Authentication Required**")
    st.info(f"{str(e)}")
    st.stop()

# Fetch margins data
m = fetch_margins(kite, segment="equity")

# Load thresholds from config
green_max = get_config("margins", "green_max", 0.55)
yellow_max = get_config("margins", "yellow_max", 0.66)

dash = margin_dashboard_view(m, green_max=green_max, yellow_max=yellow_max)

widget_data = MarginWidgetData(
    used_pct=dash.used_pct,
    indicator=dash.indicator,
    available_margin=dash.available_margin,
    used_margin=dash.used_margin,
)

# Main page title
st.title("Risk Dashboard")

# ========================================================================
# ROW 1: Three widgets side-by-side
# ========================================================================
col1, col2, col3 = st.columns([1, 1, 1])

with col1:
    # Widget 1: Margin Utilized
    render_margin_utilization_widget(widget_data, title="Margin utilized (Used / Total)")

with col2:
    # Widget 2: Open Exposure (simplified)
    render_open_exposure_kpi()

with col3:
    # Widget 3: Positions without SL
    render_positions_without_sl()

# ========================================================================
# ROW 2: Full-width positions table
# ========================================================================
st.markdown("<br>", unsafe_allow_html=True)  # Spacing between cards and table
st.subheader("Open positions")
render_positions_table()
