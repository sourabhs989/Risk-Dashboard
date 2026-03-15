"""
Demo page showing all three margin utilization scenarios (GREEN, YELLOW, RED).

Uses the same test data and functions from the test suite.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st

from risk_dashboard.broker.kite_normalize import margin_dashboard_view
from risk_dashboard.ui.widgets.margin_utilization import (
    MarginWidgetData,
    render_margin_utilization_widget,
)

st.set_page_config(page_title="Demo - Risk Dashboard", layout="wide")
st.title("🎨 Widget Demo - All Scenarios")

st.markdown(
    "This page demonstrates the margin utilization widget in all three scenarios. "
    "The data and functions used here are the same as in the unit tests."
)

# Test scenarios from test_margin_utilization.py
# Using the exact same data structures and processing as the tests

scenarios = [
    {
        "name": "GREEN Scenario",
        "description": "Low margin usage: 30%",
        "margins_data": {
            "net": 700000.0,  # Available
            "utilised": {"debits": 300000.0},  # Used
        },
    },
    {
        "name": "YELLOW Scenario",
        "description": "Medium margin usage: 60%",
        "margins_data": {
            "net": 400000.0,  # Available
            "utilised": {"debits": 600000.0},  # Used
        },
    },
    {
        "name": "RED Scenario",
        "description": "High margin usage: 75%",
        "margins_data": {
            "net": 250000.0,  # Available
            "utilised": {"debits": 750000.0},  # Used
        },
    },
]

# Process each scenario using the same function as tests
processed_scenarios = []
for scenario in scenarios:
    # Use margin_dashboard_view() just like the tests do
    dash = margin_dashboard_view(scenario["margins_data"], green_max=0.55, yellow_max=0.66)
    
    # Create widget data just like the tests do
    widget_data = MarginWidgetData(
        used_pct=dash.used_pct,
        indicator=dash.indicator,
        available_margin=dash.available_margin,
        used_margin=dash.used_margin,
    )
    
    processed_scenarios.append({
        **scenario,
        "dashboard": dash,
        "widget_data": widget_data,
    })

# Display all three scenarios side by side
st.header("All Three Scenarios")

col1, col2, col3 = st.columns(3)

for i, scenario in enumerate(processed_scenarios):
    with [col1, col2, col3][i]:
        st.subheader(scenario["name"])
        st.caption(scenario["description"])
        st.caption(f"Used: {scenario['widget_data'].used_pct:.1%}")
        
        # Render the widget using the same function as tests
        render_margin_utilization_widget(
            scenario["widget_data"],
            title="Margin utilized (Used / Total)"
        )

# Show details
st.markdown("---")
st.header("Scenario Details")

for scenario in processed_scenarios:
    with st.expander(f"{scenario['name']} - Details"):
        st.write("**Raw Margins Data:**")
        st.json(scenario["margins_data"])
        
        st.write("**Processed Dashboard Data:**")
        dash = scenario["dashboard"]
        st.write(f"- Used %: {dash.used_pct:.2%}")
        st.write(f"- Indicator: {dash.indicator}")
        st.write(f"- Available Margin: ₹{dash.available_margin:,.2f}")
        st.write(f"- Used Margin: ₹{dash.used_margin:,.2f}")
        st.write(f"- Total Margin: ₹{dash.total_margin:,.2f}")
