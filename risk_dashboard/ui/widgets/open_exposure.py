"""
Open Exposure Widget

UI widget that displays open exposure risk. 
STRICTLY consumes outputs from business logic - NO calculations in UI.
"""
import logging
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st
import pandas as pd

from risk_dashboard.broker.kite_client import get_gtt_orders, get_orders, get_positions
from risk_dashboard.kite_auth import ensure_kite
from risk_dashboard.risk.open_exposure import (
    OpenExposureResult,
    compute_total_open_exposure,
)
from risk_dashboard.storage.store import get_config
from risk_dashboard.storage.hedge_overrides import set_hedge_override
from risk_dashboard.ui.widgets.margin_utilization import format_inr_indian

logger = logging.getLogger(__name__)

# Reuse exposure within this many seconds to avoid duplicate Kite calls on the same
# Streamlit rerun (Control Center + Journal both call get_exposure_result). Manual
# Refresh clears last_exposure_result so the next run always fetches.
EXPOSURE_FETCH_TTL_SEC = 8.0


def fetch_exposure_data() -> tuple[Optional[dict], Optional[list], Optional[list], list[str]]:
    """
    Fetch positions, orders, and GTT orders data with error handling.
    
    Returns:
        Tuple of (positions_dict, orders_list, gtt_orders_list, errors_list)
    """
    errors = []
    positions = None
    orders = None
    gtt_orders = None

    t_ensure = time.perf_counter()
    try:
        kite = ensure_kite()
        has_token = hasattr(kite, 'access_token') and kite.access_token is not None
        logger.debug(f"fetch_exposure_data: kite id={id(kite)}, token set? {has_token}")
    except RuntimeError as e:
        errors.append(f"Authentication required. Please authenticate via the Authentication page.")
        return None, None, None, errors
    except Exception as e:
        errors.append(f"Authentication failed: {str(e)}")
        return None, None, None, errors
    
    # Fetch positions
    t_pos = time.perf_counter()
    try:
        positions = get_positions(kite)
    except Exception as e:
        errors.append(f"Failed to fetch positions: {str(e)}")
    t_pos_elapsed = time.perf_counter() - t_pos

    # Fetch regular orders
    t_ord = time.perf_counter()
    try:
        orders = get_orders(kite)
    except Exception as e:
        errors.append(f"Failed to fetch orders: {str(e)}")
    t_ord_elapsed = time.perf_counter() - t_ord

    # Fetch GTT orders
    t_gtt = time.perf_counter()
    try:
        gtt_orders = get_gtt_orders(kite)
    except Exception as e:
        errors.append(f"Failed to fetch GTT orders: {str(e)}")
        gtt_orders = []
    t_gtt_elapsed = time.perf_counter() - t_gtt

    try:
        import streamlit as _st

        n = _st.session_state.setdefault("v2_perf_exposure_call_index", 0) + 1
        _st.session_state["v2_perf_exposure_call_index"] = n
        r = _st.session_state.setdefault("v2_perf_report", {})
        r[f"exposure_call_{n}_kite_positions_s"] = round(t_pos_elapsed, 3)
        r[f"exposure_call_{n}_kite_orders_s"] = round(t_ord_elapsed, 3)
        r[f"exposure_call_{n}_kite_gtt_s"] = round(t_gtt_elapsed, 3)
        r[f"exposure_call_{n}_kite_fetch_total_s"] = round(
            t_pos_elapsed + t_ord_elapsed + t_gtt_elapsed, 3
        )
        r[f"exposure_call_{n}_ensure_kite_s"] = round(t_ensure_elapsed, 3)
    except Exception:
        pass
    logger.debug(
        "V2_PERF fetch_exposure_data kite: positions=%.3fs orders=%.3fs gtt=%.3fs",
        t_pos_elapsed,
        t_ord_elapsed,
        t_gtt_elapsed,
    )

    return positions, orders, gtt_orders, errors


def _get_status_color_hex(status: str) -> str:
    """Map exposure status to color hex. NO logic, just mapping."""
    color_map = {
        "GREEN": "#16a34a",
        "YELLOW": "#eab308",
        "RED": "#dc2626",
        "DARK_RED": "#991b1b",
    }
    return color_map.get(status, "#6b7280")


def _get_protection_source_display(source: str) -> str:
    """Map protection source to display string. NO logic, just mapping."""
    source_map = {
        "regular_sl": "SL",
        "gtt": "GTT",
    }
    return source_map.get(source, source.upper())


def get_exposure_result() -> Optional[OpenExposureResult]:
    """
    Fetch and compute exposure result. Returns None if data unavailable.
    This is a shared function used by multiple widgets.
    """
    # Initialize session state
    if "last_exposure_result" not in st.session_state:
        st.session_state.last_exposure_result = None
    if "force_recalculate_exposure" not in st.session_state:
        st.session_state.force_recalculate_exposure = False
    if "exposure_calculation_count" not in st.session_state:
        st.session_state.exposure_calculation_count = 0
    if "last_exposure_fetch_ts" not in st.session_state:
        st.session_state.last_exposure_fetch_ts = 0.0

    # Check if we need to force recalculation (e.g., hedge override changed)
    force_recalc = st.session_state.force_recalculate_exposure

    # Same-rerun reuse: Journal runs after CC; skip second Kite round-trip.
    if (
        not force_recalc
        and st.session_state.last_exposure_result is not None
        and (time.time() - float(st.session_state.last_exposure_fetch_ts or 0))
        < EXPOSURE_FETCH_TTL_SEC
    ):
        return st.session_state.last_exposure_result

    # Get risk capital from config
    risk_capital = get_config("open_exposure", "risk_capital", 1000000.0)

    _t0 = time.perf_counter()
    # Fetch data
    positions, orders, gtt_orders, fetch_errors = fetch_exposure_data()
    _t_after_fetch = time.perf_counter()

    # Call business logic to compute exposure
    if positions is None or orders is None:
        if st.session_state.last_exposure_result is not None and not force_recalc:
            return st.session_state.last_exposure_result
        else:
            return None
    else:
        # Always recalculate - don't cache to ensure fresh data with latest overrides
        result = compute_total_open_exposure(
            positions=positions,
            orders=orders,
            risk_capital=risk_capital,
            gtt_orders=gtt_orders
        )
        _t_compute = time.perf_counter() - _t_after_fetch
        _t_total = time.perf_counter() - _t0
        st.session_state.last_exposure_result = result
        st.session_state.last_exposure_fetch_ts = time.time()
        st.session_state.force_recalculate_exposure = False  # Reset flag
        st.session_state.exposure_calculation_count += 1
        n = st.session_state.get("v2_perf_exposure_call_index", 1)
        r = st.session_state.setdefault("v2_perf_report", {})
        r[f"exposure_call_{n}_compute_open_exposure_s"] = round(_t_compute, 3)
        r[f"exposure_call_{n}_get_exposure_total_s"] = round(_t_total, 3)
        r[f"exposure_call_{n}_fetch_network_s"] = round(_t_after_fetch - _t0, 3)
        logger.info(
            "V2_PERF get_exposure_result call#%s fetch_network_s=%.3fs compute_open_exposure_s=%.3fs total=%.3fs",
            n,
            _t_after_fetch - _t0,
            _t_compute,
            _t_total,
        )
        return result


def render_open_exposure_kpi() -> None:
    """
    Render simplified Open Exposure KPI widget (for Row 1, middle column).
    Shows: Total ₹, Exposure %, Risk Capital ₹
    """
    result = get_exposure_result()
    
    if result is None:
        st.error("Unable to fetch data")
        return
    
    status = result.exposure_status  # From business logic
    color_hex = _get_status_color_hex(status)
    
    # Build background and border styles
    bg_color = "rgba(153, 27, 27, 0.15)" if status == "DARK_RED" else "rgba(255,255,255,0.03)"
    border_style = "border: 3px solid #991b1b;" if status == "DARK_RED" else ""
    
    # Main KPI card - consistent styling with other cards
    kpi_html = f"""
    <div style="border-left: 6px solid {color_hex}; border-top: 1px solid rgba(255,255,255,0.14); border-right: 1px solid rgba(255,255,255,0.14); border-bottom: 1px solid rgba(255,255,255,0.14); border-radius: 14px; padding: 16px; background: {bg_color}; height: 100%; {border_style}">
        <div style="font-size: 14px; opacity: 0.8; margin-bottom: 8px;">Open Exposure</div>
        <div style="font-size: 40px; font-weight: 800; color: {color_hex}; margin-bottom: 6px; line-height: 1;">{format_inr_indian(result.total_risk_rupees)}</div>
        <div style="font-size: 18px; opacity: 0.9; margin-bottom: 4px;">{result.total_exposure_pct:.2f}% of Risk Capital</div>
        <div style="font-size: 13px; opacity: 0.9; margin-top: 4px;">Risk Capital: {format_inr_indian(result.risk_capital)}</div>
    </div>
    """
    st.markdown(kpi_html, unsafe_allow_html=True)


def render_positions_without_sl() -> None:
    """
    Render Positions without SL widget (for Row 1, right column).
    Shows only the count, with number colored red/green.
    """
    result = get_exposure_result()
    
    if result is None:
        st.error("Unable to fetch data")
        return
    
    unprotected_count = result.unprotected_positions_count  # From business logic
    
    # Color: red if count > 0, green if 0
    if unprotected_count > 0:
        color_hex = "#dc2626"  # Red
        dot_color = "#dc2626"
    else:
        color_hex = "#16a34a"  # Green
        dot_color = "#16a34a"
    
    # Widget card - consistent styling with other cards
    widget_html = f"""
    <div style="border-left: 6px solid {dot_color}; border-top: 1px solid rgba(255,255,255,0.14); border-right: 1px solid rgba(255,255,255,0.14); border-bottom: 1px solid rgba(255,255,255,0.14); border-radius: 14px; padding: 16px; background: rgba(255,255,255,0.03); height: 100%;">
        <div style="font-size: 14px; opacity: 0.8; margin-bottom: 8px;">Positions without SL</div>
        <div style="font-size: 40px; font-weight: 800; color: {color_hex}; line-height: 1;">{unprotected_count}</div>
    </div>
    """
    st.markdown(widget_html, unsafe_allow_html=True)


def render_positions_table() -> None:
    """
    Render full-width table of all open positions with risk data.
    """
    result = get_exposure_result()
    
    if result is None:
        st.error("Unable to fetch data")
        return
    
    # Combine protected and unprotected positions for display
    all_positions = []
    
    # Helper to build instrument key (must match business logic format)
    def _get_instrument_key(exchange: str, symbol: str, product: Optional[str] = None) -> str:
        # Match the format used in business logic: include product if available
        if product and product.strip():
            return f"{exchange}:{symbol}:{product}"
        return f"{exchange}:{symbol}"
    
    # Add protected positions
    for pos in result.protected_positions:
        all_positions.append({
            "exchange": pos.exchange,
            "symbol": pos.tradingsymbol,
            "side": pos.direction,
            "position_qty": pos.quantity,
            "covered_qty": pos.covered_qty,
            "unprotected_qty": pos.unprotected_qty,
            "entry_price": pos.entry_price,
            "stop_trigger_price": pos.stop_trigger,
            "protection_source": _get_protection_source_display(pos.source_used),
            "risk_rupees": pos.risk_rupees,
            "risk_pct_of_capital": pos.risk_pct_of_capital,
            "flags": pos.flags,
            "is_hedge": pos.is_hedge,
            "hedge_mode": pos.hedge_mode,
            "instrument_key": _get_instrument_key(pos.exchange, pos.tradingsymbol, pos.product if hasattr(pos, 'product') else None),
        })
    
    # Add unprotected positions
    for pos in result.unprotected_positions:
        all_positions.append({
            "exchange": pos.exchange,
            "symbol": pos.tradingsymbol,
            "side": pos.direction,
            "position_qty": pos.quantity,
            "covered_qty": 0,
            "unprotected_qty": pos.quantity,
            "entry_price": pos.entry_price if pos.entry_price else None,
            "stop_trigger_price": None,
            "protection_source": "NONE",
            "risk_rupees": 0.0,
            "risk_pct_of_capital": 0.0,
            "flags": pos.flags,
            "is_hedge": pos.is_hedge,
            "hedge_mode": pos.hedge_mode,
            "instrument_key": _get_instrument_key(pos.exchange, pos.tradingsymbol, pos.product if hasattr(pos, 'product') else None),
        })
    
    if not all_positions:
        st.info("No open positions found.")
        return
    
    # Sort by risk_rupees DESC (from business logic)
    all_positions.sort(key=lambda x: x["risk_rupees"], reverse=True)
    
    # Create table data with hedge info
    table_data = []
    for pos in all_positions:
        hedge_display = "✓" if pos["is_hedge"] else ""
        if pos["hedge_mode"] != "NONE":
            hedge_display += f" ({pos['hedge_mode']})"
        
        table_data.append({
            "Exchange": pos["exchange"],
            "Symbol": pos["symbol"],
            "Side": pos["side"],
            "Position Qty": pos["position_qty"],
            "Covered Qty": pos["covered_qty"],
            "Unprotected Qty": pos["unprotected_qty"],
            "Entry Price": f"₹{pos['entry_price']:.2f}" if pos["entry_price"] else "—",
            "Stop Trigger": f"₹{pos['stop_trigger_price']:.2f}" if pos["stop_trigger_price"] else "—",
            "Protection": pos["protection_source"],
            "Risk (₹)": format_inr_indian(pos["risk_rupees"]),
            "Risk (%)": f"{pos['risk_pct_of_capital']:.2f}%",
            "Hedge?": hedge_display,
            "_instrument_key": pos["instrument_key"],  # Hidden column for override lookup
            "_is_hedge": pos["is_hedge"],  # Hidden column for current state
        })
    
    # Create DataFrame
    df = pd.DataFrame(table_data)
    
    # Display table title and column headers
    st.markdown("**Open Positions**")
    header_cols = st.columns([1, 2, 1, 1, 1, 1, 1.5, 1.5, 1.5, 1.5, 1, 1, 1])
    headers = [
        "Exchange", "Symbol", "Side", "Position Qty", "Covered Qty", "Unprotected Qty",
        "Entry Price", "Stop Trigger", "Protection", "Risk (₹)", "Risk (%)", "Hedge?", "Mode"
    ]
    for i, label in enumerate(headers):
        with header_cols[i]:
            st.markdown(f"<span style='font-size: 12px; font-weight: 600; opacity: 0.9;'>{label}</span>", unsafe_allow_html=True)
    
    # Create interactive table with checkboxes
    for idx, row in df.iterrows():
        instrument_key = row["_instrument_key"]
        current_is_hedge = row["_is_hedge"]
        # Use instrument_key only for checkbox key (stable across reruns, no index)
        checkbox_key = f"hedge_checkbox_{instrument_key}"
        
        cols = st.columns([1, 2, 1, 1, 1, 1, 1.5, 1.5, 1.5, 1.5, 1, 1, 1])
        
        with cols[0]:
            st.write(row["Exchange"])
        with cols[1]:
            st.write(row["Symbol"])
        with cols[2]:
            st.write(row["Side"])
        with cols[3]:
            st.write(f"{row['Position Qty']:,}")
        with cols[4]:
            st.write(f"{row['Covered Qty']:,}")
        with cols[5]:
            # Highlight unprotected qty only when it's partial hedge AND not yet identified as hedge leg
            is_partial_hedge = row["Unprotected Qty"] > 0 and not current_is_hedge
            if is_partial_hedge:
                style = (
                    'background-color: #dc2626; color: white; padding: 6px 8px; border-radius: 6px; '
                    'font-weight: 700; border: 2px solid #b91c1c;'
                )
            else:
                style = ''
            st.markdown(f'<div style="{style}">{row["Unprotected Qty"]:,}</div>', unsafe_allow_html=True)
        with cols[6]:
            st.write(row["Entry Price"])
        with cols[7]:
            st.write(row["Stop Trigger"])
        with cols[8]:
            # Highlight protection if NONE and not identified as hedge leg
            show_protection_alert = row["Protection"] == "NONE" and not current_is_hedge
            style = 'background-color: rgba(220, 38, 38, 0.2); padding: 4px; border-radius: 4px;' if show_protection_alert else ''
            st.markdown(f'<div style="{style}">{row["Protection"]}</div>', unsafe_allow_html=True)
        with cols[9]:
            st.write(row["Risk (₹)"])
        with cols[10]:
            st.write(row["Risk (%)"])
        with cols[11]:
            # Hedge checkbox
            new_value = st.checkbox(
                "Hedge",
                value=current_is_hedge,
                key=checkbox_key,
                label_visibility="hidden"
            )
            # Only save and rerun if value actually changed from what we last saved
            last_saved_key = f"hedge_last_saved_{instrument_key}"
            if new_value != current_is_hedge:
                # Check if we've already processed this change in this session
                if last_saved_key not in st.session_state or st.session_state[last_saved_key] != new_value:
                    set_hedge_override(instrument_key, new_value)
                    st.session_state[last_saved_key] = new_value
                    # Force recalculation on next render
                    st.session_state.force_recalculate_exposure = True
                    # Clear cached exposure result to force fresh calculation
                    if "last_exposure_result" in st.session_state:
                        del st.session_state["last_exposure_result"]
                    st.session_state["last_exposure_fetch_ts"] = 0.0
                    st.rerun()
        with cols[12]:
            # Show hedge mode only if is_hedge is True (get from original pos data, not row)
            # Find the original position data to get is_hedge and hedge_mode
            pos_data = next((p for p in all_positions if p["instrument_key"] == instrument_key), None)
            if pos_data and pos_data["is_hedge"] and pos_data["hedge_mode"] != "NONE":
                mode_colors = {
                    "ACTIVE": "#16a34a",
                    "RESERVE": "#eab308",
                    "CANDIDATE": "#f59e0b",
                }
                mode = pos_data["hedge_mode"]
                color = mode_colors.get(mode, "#6b7280")
                st.markdown(f'<span style="color: {color}; font-size: 11px;">{mode}</span>', unsafe_allow_html=True)
    
    # For interactive checkboxes, we need the loop above


def render_open_exposure_widget() -> None:
    """
    Render the Open Exposure widget.
    
    This function:
    - Fetches data and calls business logic
    - Renders results from OpenExposureResult
    - NO calculations, NO threshold evaluation, NO risk math
    """
    st.header("📊 Open Exposure")
    
    # Initialize session state
    if "last_exposure_result" not in st.session_state:
        st.session_state.last_exposure_result = None
    if "last_exposure_timestamp" not in st.session_state:
        st.session_state.last_exposure_timestamp = None
    
    # Refresh button
    col1, col2 = st.columns([3, 1])
    with col2:
        if st.button("🔄 Refresh", key="refresh_exposure"):
            st.session_state.last_exposure_result = None
            st.rerun()
    
    # Get risk capital from config
    risk_capital = get_config("open_exposure", "risk_capital", 1000000.0)
    
    # Fetch data
    positions, orders, gtt_orders, fetch_errors = fetch_exposure_data()
    
    # Call business logic to compute exposure
    if positions is None or orders is None:
        if st.session_state.last_exposure_result is not None:
            st.warning("⚠️ Using last known data. Some APIs failed to fetch.")
            result = st.session_state.last_exposure_result
        else:
            st.error("❌ Unable to fetch data. Please check authentication and try again.")
            for error in fetch_errors:
                st.error(f"  - {error}")
            return
    else:
        # Business logic computes everything
        result = compute_total_open_exposure(
            positions=positions,
            orders=orders,
            risk_capital=risk_capital,
            gtt_orders=gtt_orders
        )
        st.session_state.last_exposure_result = result
        st.session_state.last_exposure_timestamp = datetime.now()
    
    # Display business logic errors if any
    if result.errors:
        for error in result.errors:
            st.warning(f"⚠️ {error}")
    
    # ========================================================================
    # 1️⃣ OPEN EXPOSURE KPI (Primary, Top, Dominant)
    # ========================================================================
    
    status = result.exposure_status  # From business logic
    color_hex = _get_status_color_hex(status)
    
    # Build background and border styles
    bg_color = "rgba(153, 27, 27, 0.15)" if status == "DARK_RED" else "rgba(255,255,255,0.03)"
    border_style = "border: 3px solid #991b1b;" if status == "DARK_RED" else ""
    warning_icon = "⚠️" if status in ["YELLOW", "RED", "DARK_RED"] else ""
    
    # Build warning message for DARK_RED
    warning_html = ""
    if status == "DARK_RED":
        warning_html = '<div style="background: #991b1b; color: white; padding: 12px; border-radius: 8px; margin-top: 12px; font-weight: 800; font-size: 18px; text-align: center;">⚠️ RISK APPETITE BREACHED — STOP TRADING</div>'
    
    # Main KPI card
    kpi_html = f"""
    <div style="border-left: 6px solid {color_hex}; border-radius: 14px; padding: 20px; background: {bg_color}; margin-bottom: 24px; {border_style}">
        <div style="font-size: 14px; opacity: 0.8; margin-bottom: 8px;">Open Exposure {warning_icon}</div>
        <div style="font-size: 42px; font-weight: 800; color: {color_hex}; margin-bottom: 6px;">{format_inr_indian(result.total_risk_rupees)}</div>
        <div style="font-size: 20px; opacity: 0.9; margin-bottom: 4px;">{result.total_exposure_pct:.2f}% of Risk Capital</div>
        <div style="font-size: 12px; opacity: 0.7; margin-top: 8px;">Risk Capital: {format_inr_indian(result.risk_capital)}</div>
        {warning_html}
    </div>
    """
    st.markdown(kpi_html, unsafe_allow_html=True)
    
    # ========================================================================
    # 2️⃣ POSITIONS WITHOUT STOP LOSS (Critical Alert KPI)
    # ========================================================================
    
    unprotected_count = result.unprotected_positions_count  # From business logic
    
    if unprotected_count > 0:
        unprotected_html = f"""
        <div style="background: #dc2626; color: white; padding: 20px; border-radius: 12px; margin-bottom: 24px; text-align: center;">
            <div style="font-size: 16px; margin-bottom: 8px; font-weight: 600;">🚨 POSITIONS WITHOUT STOP LOSS</div>
            <div style="font-size: 48px; font-weight: 800; margin-bottom: 8px;">{unprotected_count}</div>
            <div style="font-size: 14px; opacity: 0.9;">Total unprotected quantity: {result.total_unprotected_qty}</div>
        </div>
        """
        st.markdown(unprotected_html, unsafe_allow_html=True)
    else:
        st.success("✅ **All positions protected** - No positions without stop loss")
    
    # ========================================================================
    # 3️⃣ OPEN POSITIONS RISK TABLE (Core Diagnostic)
    # ========================================================================
    
    # Combine protected and unprotected positions for display
    all_positions = []
    
    # Add protected positions
    for pos in result.protected_positions:
        all_positions.append({
            "exchange": pos.exchange,
            "symbol": pos.tradingsymbol,
            "side": pos.direction,
            "position_qty": pos.quantity,
            "covered_qty": pos.covered_qty,
            "unprotected_qty": pos.unprotected_qty,
            "entry_price": pos.entry_price,
            "stop_trigger_price": pos.stop_trigger,
            "protection_source": _get_protection_source_display(pos.source_used),
            "risk_rupees": pos.risk_rupees,
            "risk_pct_of_capital": pos.risk_pct_of_capital,  # From business logic
            "flags": pos.flags,
            "is_protected": True,
        })
    
    # Add unprotected positions
    for pos in result.unprotected_positions:
        all_positions.append({
            "exchange": pos.exchange,
            "symbol": pos.tradingsymbol,
            "side": pos.direction,
            "position_qty": pos.quantity,
            "covered_qty": 0,
            "unprotected_qty": pos.quantity,
            "entry_price": pos.entry_price if pos.entry_price else None,
            "stop_trigger_price": None,
            "protection_source": "NONE",
            "risk_rupees": 0.0,
            "risk_pct_of_capital": 0.0,
            "flags": pos.flags,
            "is_protected": False,
        })
    
    if all_positions:
        st.subheader("Open Positions Risk Table")
        
        # Sort by risk_rupees DESC (from business logic)
        all_positions.sort(key=lambda x: x["risk_rupees"], reverse=True)
        
        # Create table data
        table_data = []
        for pos in all_positions:
            table_data.append({
                "Exchange": pos["exchange"],
                "Symbol": pos["symbol"],
                "Side": pos["side"],
                "Position Qty": pos["position_qty"],
                "Covered Qty": pos["covered_qty"],
                "Unprotected Qty": pos["unprotected_qty"],
                "Entry Price": f"₹{pos['entry_price']:.2f}" if pos["entry_price"] else "N/A",
                "Stop Trigger": f"₹{pos['stop_trigger_price']:.2f}" if pos["stop_trigger_price"] else "N/A",
                "Protection": pos["protection_source"],
                "Risk (₹)": format_inr_indian(pos["risk_rupees"]),
                "Risk (%)": f"{pos['risk_pct_of_capital']:.2f}%",  # From business logic
                "Flags": ", ".join(pos["flags"]) if pos["flags"] else "",
            })
        
        # Display table using pandas DataFrame for better formatting
        df = pd.DataFrame(table_data)
        st.dataframe(
            df,
            use_container_width=True,
            hide_index=True,
        )
        
        # Show flags explanation if any positions have flags
        positions_with_flags = [p for p in all_positions if p["flags"]]
        if positions_with_flags:
            with st.expander("📋 Flags Explanation"):
                for pos in positions_with_flags:
                    st.write(f"**{pos['exchange']}:{pos['symbol']}**")
                    for flag in pos["flags"]:
                        if flag == "risk_zero_trailing":
                            st.write(f"  - `{flag}`: Trailing stop-loss in profit (risk is zero)")
                        elif flag == "missing_entry_price":
                            st.write(f"  - `{flag}`: Entry price missing, risk cannot be computed")
                        else:
                            st.write(f"  - `{flag}`")
    else:
        st.info("No open positions found.")
    
    # ========================================================================
    # 4️⃣ DATA FRESHNESS & TRUST INDICATOR
    # ========================================================================
    
    # Parse timestamp from business logic
    try:
        timestamp = datetime.fromisoformat(result.as_of_utc.replace('Z', '+00:00'))
        last_update_str = timestamp.strftime("%Y-%m-%d %H:%M:%S UTC")
    except:
        last_update_str = result.as_of_utc
    
    # Determine data health status from business logic flags
    data_health = "OK"
    if result.data_health_flags:
        if "api_failed" in result.data_health_flags:
            data_health = "API Error"
        elif "stale_data" in result.data_health_flags:
            data_health = "Stale Data"
        elif "partial_data" in result.data_health_flags:
            data_health = "Partial Data"
    
    # Display status badge
    col1, col2, col3 = st.columns([1, 1, 1])
    with col3:
        if data_health == "OK":
            st.success(f"✅ {data_health}")
        elif data_health == "API Error":
            st.error(f"❌ {data_health}")
        else:
            st.warning(f"⚠️ {data_health}")
    
    st.caption(f"Last updated: {last_update_str}")
