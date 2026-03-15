"""
Configuration Inputs Page

Allows users to configure risk parameters through the UI.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st

from risk_dashboard.storage.store import (
    get_config,
    get_section_config,
    set_config,
    init_default_config,
    get_config_entry,
)

# Initialize defaults on first load
if "config_initialized" not in st.session_state:
    init_default_config()
    st.session_state.config_initialized = True

st.set_page_config(page_title="Inputs - Risk Dashboard", layout="wide")
st.title("⚙️ Configuration Inputs")

st.markdown("Configure risk management parameters. Changes are saved immediately.")

# --- Margins Section ---
st.header("📊 Margins")

col1, col2 = st.columns(2)

with col1:
    max_used_margin_pct = st.number_input(
        "Max Used Margin %",
        min_value=0.0,
        max_value=1.0,
        value=float(get_config("margins", "max_used_margin_pct", 0.66)),
        step=0.01,
        format="%.2f",
        help="Maximum allowed margin utilization (0.66 = 66%)",
        key="max_used_margin_pct_input",
    )
    
    if st.button("Save Max Used Margin %", key="save_max_used"):
        set_config(
            "margins",
            "max_used_margin_pct",
            max_used_margin_pct,
            description="Maximum allowed margin utilization percentage (0-1)",
        )
        st.success(f"Saved: Max Used Margin % = {max_used_margin_pct:.1%}")
        st.rerun()

with col2:
    green_max = st.number_input(
        "Green Threshold",
        min_value=0.0,
        max_value=1.0,
        value=float(get_config("margins", "green_max", 0.55)),
        step=0.01,
        format="%.2f",
        help="Margin % below which indicator is GREEN",
        key="green_max_input",
    )
    
    if st.button("Save Green Threshold", key="save_green"):
        set_config(
            "margins",
            "green_max",
            green_max,
            description="Green indicator threshold (0-1)",
        )
        st.success(f"Saved: Green Threshold = {green_max:.1%}")
        st.rerun()

col3, col4 = st.columns(2)

with col3:
    yellow_max = st.number_input(
        "Yellow Threshold",
        min_value=0.0,
        max_value=1.0,
        value=float(get_config("margins", "yellow_max", 0.66)),
        step=0.01,
        format="%.2f",
        help="Margin % below which indicator is YELLOW (above is RED)",
        key="yellow_max_input",
    )
    
    if st.button("Save Yellow Threshold", key="save_yellow"):
        set_config(
            "margins",
            "yellow_max",
            yellow_max,
            description="Yellow indicator threshold (0-1)",
        )
        st.success(f"Saved: Yellow Threshold = {yellow_max:.1%}")
        st.rerun()

# Validation warning
if green_max >= yellow_max:
    st.warning("⚠️ Green threshold should be less than Yellow threshold for proper color coding.")

# Current values display
st.markdown("---")
st.subheader("Current Margins Configuration")
margins_config = get_section_config("margins")
if margins_config:
    for key, value in margins_config.items():
        entry = get_config_entry("margins", key)
        desc = entry.description if entry else None
        st.text(f"**{key}**: {value} {f'({desc})' if desc else ''}")

# --- Placeholder for future sections ---
st.markdown("---")
st.header("📉 Loss Limits")
st.info("Loss limit configuration will be available in a future update.")

st.markdown("---")
st.header("🎯 Per-Trade Risk")
st.info("Per-trade risk configuration will be available in a future update.")

st.markdown("---")
st.header("📊 Concentration Risk")
st.info("Concentration risk configuration will be available in a future update.")
