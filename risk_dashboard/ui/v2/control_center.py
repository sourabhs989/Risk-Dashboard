"""
V2 Control Center page: intraday cockpit.
Top nav, 5 KPI cards, open positions table, today panels (Summary, Quick Checks, Discipline Nudge).
"""
from __future__ import annotations

import html
import re
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, List, Optional
from urllib.parse import quote, unquote

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st

from risk_dashboard.ui.v2.theme import (
    FONT_BASE,
    FONT_TITLE,
    FONT_KPI,
    FONT_KPI_SUB,
    FONT_SECTION,
    FONT_PANEL_TITLE,
    FONT_PANEL_BODY,
    FONT_CALLOUT,
    FONT_CAPTION,
    CARD_PADDING,
    CARD_MIN_HEIGHT,
    ROW_PADDING,
    PANEL_PADDING,
)
from risk_dashboard.ui.v2.config import (
    margin_state,
    open_risk_state,
    positions_without_sl_state,
    is_high_risk_position,
    daily_r_state,
    daily_loss_guardrail_label,
    open_risk_guardrail_label,
    sl_coverage_guardrail_label,
    DAILY_LOSS_LIMIT_R,
    RISK_R_AMBER_THRESHOLD,
    RISK_R_RED_THRESHOLD,
)
from risk_dashboard.ui.v2.data_helpers import (
    get_risk_capital,
    get_risk_per_trade_amount,
    compute_today_summary,
)
from risk_dashboard.ui.v2.nudge_engine import NudgeState, compute_nudge
from risk_dashboard.journal.dashboard_sync import run_dashboard_trade_sync
from risk_dashboard.storage.daily_summary import ensure_previous_day_snapshot
from risk_dashboard.storage.daily_snapshots import (
    upsert_snapshot,
    get_snapshot,
    _today_ist as snapshot_today_ist,
)
from risk_dashboard.ui.widgets.margin_utilization import format_inr_indian
from risk_dashboard.ui.widgets.open_exposure import get_exposure_result
from risk_dashboard.broker.kite_client import fetch_margins
from risk_dashboard.broker.kite_normalize import margin_dashboard_view
from risk_dashboard.storage.store import get_config
from risk_dashboard.storage.deleted_positions import (
    add_deleted_position,
    build_position_key,
)
from risk_dashboard.kite_auth import ensure_kite


# ---------------------------------------------------------------------------
# Color helpers (green / amber / red only)
# ---------------------------------------------------------------------------
def _state_hex(state: str) -> str:
    m = {"GREEN": "#16a34a", "AMBER": "#eab308", "RED": "#dc2626"}
    return m.get(state, "#6b7280")


def _protection_display(source: str) -> str:
    return "SL" if source in ("regular_sl", "SL") else ("GTT" if source == "gtt" else source.upper())


# Pill base style for Protection and Side columns (muted, professional)
_PILL_BASE = "padding:2px 8px;border-radius:12px;font-size:0.8em;display:inline-block;text-align:center;white-space:nowrap;"


def _protection_pill_html(protection_display: str) -> str:
    """Return HTML for Protection column: SL (muted blue), GTT (muted purple), HEDGE (neutral grey), NONE (muted red)."""
    text = protection_display
    if "NONE" in text or "⚠" in text:
        style = f"{_PILL_BASE}background:rgba(220,38,38,0.12);color:#f87171;border:1px solid rgba(220,38,38,0.25);"
    elif text == "SL":
        style = f"{_PILL_BASE}background:rgba(59,130,246,0.15);color:#60a5fa;border:1px solid rgba(59,130,246,0.25);"
    elif text == "GTT":
        style = f"{_PILL_BASE}background:rgba(168,85,247,0.15);color:#c084fc;border:1px solid rgba(168,85,247,0.25);"
    elif text == "HEDGE":
        style = f"{_PILL_BASE}background:rgba(120,120,120,0.15);color:#9aa0a6;border:1px solid rgba(120,120,120,0.25);"
    else:
        style = f"{_PILL_BASE}background:rgba(120,120,120,0.12);color:#9aa0a6;border:1px solid rgba(120,120,120,0.2);"
    return f'<span style="{style}">{html.escape(text)}</span>'


def _side_pill_html(side: str) -> str:
    """Return HTML for Side column: LONG (soft green), SHORT (soft red)."""
    if (side or "").strip().upper() == "LONG":
        style = f"{_PILL_BASE}background:rgba(34,197,94,0.15);color:#4ade80;border:1px solid rgba(34,197,94,0.25);"
        return f'<span style="{style}">↑ LONG</span>'
    style = f"{_PILL_BASE}background:rgba(239,68,68,0.15);color:#f87171;border:1px solid rgba(239,68,68,0.25);"
    return f'<span style="{style}">↓ SHORT</span>'


def _risk_r_cell_html(risk_r_str: str, risk_r: float) -> str:
    """Return HTML for Risk (R) column: color by severity, R value prominent, severity label muted."""
    # risk_r_str is e.g. "2.38R (High)", "1.26R (Caution)", "0.00R", "—"
    if risk_r_str == "—":
        return '<span style="opacity:0.8;">—</span>'
    # Split numeric part and optional (High)/(Caution)
    m = re.match(r"^([\d.]+R)\s*(\([^)]+\))?\s*$", risk_r_str.strip())
    if not m:
        return html.escape(risk_r_str)
    r_part, severity_part = m.group(1), m.group(2) or ""
    if risk_r <= 0:
        color = "#4ade80"  # soft green
    elif risk_r > RISK_R_RED_THRESHOLD:
        color = "#f87171"  # red
    elif risk_r > RISK_R_AMBER_THRESHOLD:
        color = "#facc15"  # amber
    else:
        color = "#4ade80"  # green
    html_r = f'<span style="font-weight:700;color:{color};">{html.escape(r_part)}</span>'
    if severity_part:
        html_sev = f' <span style="font-size:0.85em;opacity:0.85;">{html.escape(severity_part)}</span>'
        return html_r + html_sev
    return html_r


# Autosave interval: 3 hours (seconds)
AUTOSAVE_INTERVAL_SEC = 3 * 60 * 60
SAVE_BUTTON_DISABLE_SEC = 2
# Run trade sync at most once per this many seconds (dashboard-level; keeps daily PnL fresh)
TRADE_SYNC_COOLDOWN_SEC = 60


@st.dialog("Confirm deletion")
def _confirm_delete_position_modal(position_key: str) -> None:
    st.warning(
        "This trade will be **permanently deleted from the database** and will be **excluded from all calculations**. "
        "It will not reappear after the next sync. If you take a new position in the same instrument later, it will show until you delete it again. "
        "This action cannot be undone."
    )
    col_del, col_can = st.columns(2)
    with col_del:
        if st.button("Permanently delete from database", type="primary", key="confirm_delete_pos"):
            add_deleted_position(position_key)
            if "last_exposure_result" in st.session_state:
                del st.session_state["last_exposure_result"]
            st.session_state["last_exposure_fetch_ts"] = 0.0
            del st.query_params["delete"]
            st.rerun()
    with col_can:
        if st.button("Cancel", key="cancel_delete_pos"):
            del st.query_params["delete"]
            st.rerun()


def _build_snapshot_payload(
    margin_used_pct: float,
    margin_available: Optional[float],
    margin_used: Optional[float],
    open_risk_total: float,
    open_risk_pct: float,
    without_sl_count: int,
    partially_protected_count: int,
    open_positions_count: int,
    hedged_count: int,
    today_summary: Any,
    open_risk_label: str,
    daily_loss_label: str,
    sl_label: str,
) -> dict:
    """Build JSON payload for daily snapshot (extensible)."""
    return {
        "margin_utilized_pct": round(margin_used_pct, 2),
        "margin_available": margin_available,
        "margin_used": margin_used,
        "open_risk_value": round(open_risk_total, 2),
        "open_risk_pct": round(open_risk_pct, 2),
        "positions_without_sl": without_sl_count,
        "positions_partial_sl": partially_protected_count,
        "open_positions_count": open_positions_count,
        "hedged_positions_count": hedged_count,
        "daily_realized_pnl": round(today_summary.daily_realized_pnl, 2),
        "daily_R": round(today_summary.daily_R, 4),
        "wins_today": today_summary.wins_today,
        "losses_today": today_summary.losses_today,
        "trades_closed_today": today_summary.trades_closed_today,
        "consecutive_losses_today": today_summary.consecutive_losses,
        "open_risk_guardrail": open_risk_label,
        "daily_loss_guardrail": daily_loss_label,
        "sl_coverage_guardrail": sl_label,
    }


# ---------------------------------------------------------------------------
# Render
# ---------------------------------------------------------------------------
def render_control_center() -> None:
    from risk_dashboard.ui.v2.perf_instrumentation import mark, timed_block

    mark("CC_enter", st)
    try:
        kite = ensure_kite()
    except RuntimeError as e:
        st.error(f"🔐 **Authentication Required** — {e}")
        return

    now_ts = time.time()
    last_sync = st.session_state.get("v2_last_trade_sync_at") or 0
    if now_ts - last_sync >= TRADE_SYNC_COOLDOWN_SEC or st.session_state.get("v2_force_trade_sync"):
        with timed_block("cc_trade_sync", st):
            try:
                run_dashboard_trade_sync(kite)
                st.session_state.v2_last_trade_sync_at = now_ts
                st.session_state.v2_force_trade_sync = False
            except Exception as e:
                import logging
                logging.getLogger(__name__).warning("Dashboard trade sync failed: %s", e)
    else:
        st.session_state.setdefault("v2_perf_report", {})["trade_sync_skipped"] = True

    with timed_block("cc_fetch_margins", st):
        try:
            m = fetch_margins(kite, segment="equity")
        except Exception:
            m = None

    green_max = get_config("margins", "green_max", 0.55)
    yellow_max = get_config("margins", "yellow_max", 0.66)
    dash = margin_dashboard_view(m or {}, green_max=green_max, yellow_max=yellow_max) if m else None
    margin_used_pct = (dash.used_pct * 100) if dash else 0.0
    margin_state_v2 = margin_state(margin_used_pct)

    with timed_block("cc_get_exposure_result", st):
        exposure_result = get_exposure_result()
    if exposure_result is None:
        st.error("Unable to fetch exposure data.")
        return

    # Delete confirmation: when URL has ?delete=KEY, show modal popup (dashboard stays visible behind)
    pending_delete_key = st.query_params.get("delete")
    if pending_delete_key:
        try:
            decoded_key = unquote(pending_delete_key)
        except Exception:
            decoded_key = pending_delete_key
        _confirm_delete_position_modal(decoded_key)
        # Don't return — render the full page so the modal appears as an overlay

    risk_capital = get_risk_capital()
    risk_per_trade = get_risk_per_trade_amount()
    with timed_block("cc_ensure_previous_day_snapshot", st):
        ensure_previous_day_snapshot(risk_per_trade)
    open_risk_total = exposure_result.total_risk_rupees
    open_risk_pct = (open_risk_total / risk_capital * 100) if risk_capital > 0 else 0.0
    open_risk_state_v2 = open_risk_state(open_risk_pct)
    without_sl_count = exposure_result.unprotected_positions_count
    without_sl_state_v2 = positions_without_sl_state(without_sl_count)

    with timed_block("cc_compute_today_summary", st):
        today_summary = compute_today_summary()
    daily_r_state_v2 = daily_r_state(today_summary.daily_R)
    mark("CC_after_kpi_data", st)

    def _instrument_key(ex: str, sym: str, product: Optional[str] = None) -> str:
        if product and str(product).strip():
            return f"{ex}:{sym}:{product}"
        return f"{ex}:{sym}"

    def _position_key(pos_ex: str, pos_sym: str, pos_side: str, pos_qty: int, pos_entry: Optional[float], pos_product: Optional[str]) -> str:
        signed_qty = pos_qty if pos_side == "LONG" else -pos_qty
        return build_position_key(pos_ex, pos_sym, signed_qty, pos_entry or 0.0, pos_product)

    all_positions: List[dict] = []
    for pos in exposure_result.protected_positions:
        risk_r = (pos.risk_rupees / risk_per_trade) if risk_per_trade > 0 else 0.0
        product = getattr(pos, "product", None) or ""
        all_positions.append({
            "exchange": pos.exchange,
            "symbol": pos.tradingsymbol,
            "side": pos.direction,
            "position_qty": pos.quantity,
            "covered_qty": pos.covered_qty,
            "unprotected_qty": pos.unprotected_qty,
            "entry_price": pos.entry_price,
            "stop_trigger_price": pos.stop_trigger,
            "protection_source": _protection_display(pos.source_used),
            "risk_rupees": pos.risk_rupees,
            "risk_pct_of_capital": pos.risk_pct_of_capital,
            "risk_r": risk_r,
            "is_hedge": pos.is_hedge,
            "hedge_mode": pos.hedge_mode,
            "instrument_key": _instrument_key(pos.exchange, pos.tradingsymbol, getattr(pos, "product", None)),
            "product": product,
            "position_key": _position_key(pos.exchange, pos.tradingsymbol, pos.direction, pos.quantity, pos.entry_price, product),
        })
    for pos in exposure_result.unprotected_positions:
        product = getattr(pos, "product", None) or ""
        all_positions.append({
            "exchange": pos.exchange,
            "symbol": pos.tradingsymbol,
            "side": pos.direction,
            "position_qty": pos.quantity,
            "covered_qty": 0,
            "unprotected_qty": pos.quantity,
            "entry_price": pos.entry_price,
            "stop_trigger_price": None,
            "protection_source": "NONE",
            "risk_rupees": 0.0,
            "risk_pct_of_capital": 0.0,
            "risk_r": 0.0,
            "is_hedge": pos.is_hedge,
            "hedge_mode": pos.hedge_mode,
            "instrument_key": _instrument_key(pos.exchange, pos.tradingsymbol, getattr(pos, "product", None)),
            "product": product,
            "position_key": _position_key(pos.exchange, pos.tradingsymbol, pos.direction, pos.quantity, pos.entry_price, product),
        })
    all_positions.sort(key=lambda x: x["risk_rupees"], reverse=True)

    hedged_count = sum(1 for p in all_positions if p["is_hedge"])
    high_risk_count = sum(1 for p in all_positions if not p["is_hedge"] and is_high_risk_position(p["risk_pct_of_capital"]))
    high_risk_r_count = sum(1 for p in all_positions if not p["is_hedge"] and p.get("risk_r", 0) > RISK_R_AMBER_THRESHOLD)
    unprotected_list = [p for p in all_positions if p["protection_source"] == "NONE" and not p["is_hedge"]]
    partially_protected_list = [p for p in all_positions if p["protection_source"] != "NONE" and p["unprotected_qty"] > 0 and not p["is_hedge"]]
    partially_protected_count = len(partially_protected_list)

    try:
        ts = datetime.fromisoformat(exposure_result.as_of_utc.replace("Z", "+00:00"))
        last_synced = ts.strftime("%Y-%m-%d %H:%M:%S UTC")
    except Exception:
        last_synced = exposure_result.as_of_utc

    # Guardrail labels (for payload + card5)
    open_risk_label = open_risk_guardrail_label(open_risk_pct)
    daily_loss_label = daily_loss_guardrail_label(today_summary.daily_R)
    sl_label = sl_coverage_guardrail_label(without_sl_count)

    margin_available = getattr(dash, "available_margin", None) if dash else None
    margin_used_val = getattr(dash, "used_margin", None) if dash else None

    snapshot_payload = _build_snapshot_payload(
        margin_used_pct=margin_used_pct,
        margin_available=margin_available,
        margin_used=margin_used_val,
        open_risk_total=open_risk_total,
        open_risk_pct=open_risk_pct,
        without_sl_count=without_sl_count,
        partially_protected_count=partially_protected_count,
        open_positions_count=len(all_positions),
        hedged_count=hedged_count,
        today_summary=today_summary,
        open_risk_label=open_risk_label,
        daily_loss_label=daily_loss_label,
        sl_label=sl_label,
    )

    today_str = snapshot_today_ist()
    now_utc = datetime.now(timezone.utc)
    # Autosave: one row per day (overwrite by date). If no snapshot today or last snapshot 3+ hours ago, upsert with source=auto.
    # When the page is left open, the next user interaction (rerun) will trigger autosave if 3h have passed.
    existing = get_snapshot(today_str)
    should_autosave = False
    if existing is None:
        should_autosave = True
    else:
        try:
            saved_ts = datetime.fromisoformat(existing["snapshot_ts"].replace("Z", "+00:00"))
            if (now_utc - saved_ts).total_seconds() >= AUTOSAVE_INTERVAL_SEC:
                should_autosave = True
        except Exception:
            should_autosave = True
    if should_autosave:
        upsert_snapshot(today_str, snapshot_payload, "auto", ts=now_utc.isoformat())
        existing = get_snapshot(today_str)

    last_snapshot_str = "—"
    if existing:
        try:
            t = datetime.fromisoformat(existing["snapshot_ts"].replace("Z", "+00:00"))
            last_snapshot_str = t.strftime("%H:%M:%S") + " (" + (existing.get("source") or "?") + ")"
        except Exception:
            last_snapshot_str = (existing.get("source") or "saved")

    # Pending save from global Save button (app_v2)
    if st.session_state.pop("v2_do_save", False):
        upsert_snapshot(today_str, snapshot_payload, "manual", ts=now_utc.isoformat())
        st.session_state["v2_save_pressed_at"] = now_utc
        st.success(f"Snapshot saved for {today_str} at {now_utc.strftime('%H:%M:%S')}")
        st.rerun()

    # ---------- 1) Top row: last sync / snapshot on the right (below global Refresh/Save) ----------
    _nav_left, _nav_right = st.columns([5, 1])
    with _nav_right:
        st.markdown(
            f"<p style='margin: 0; font-size: {FONT_CAPTION}px; opacity: 0.85; text-align: right;'>Last synced: {last_synced}</p>"
            f"<p style='margin: 2px 0 0 0; font-size: {FONT_CAPTION - 1}px; opacity: 0.75; text-align: right;'>Last snapshot: {last_snapshot_str}</p>",
            unsafe_allow_html=True,
        )

    st.markdown("<br>", unsafe_allow_html=True)

    # ---------- 2) KPI row: 5 cards ----------
    # Principle: fixed min-height; primary value single-line with ellipsis so tiles stay uniform (same as Journal summary)
    kpi_value_style = (
        "font-size: {0}px; font-weight: 800; line-height: 1.2; "
        "white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0;"
    ).format(FONT_KPI)
    card_style_base = (
        f"border-radius: 12px; padding: {CARD_PADDING}px; height: 100%; min-height: {CARD_MIN_HEIGHT}px; overflow: hidden; "
        "border: 1px solid rgba(255,255,255,0.12); background: rgba(255,255,255,0.04);"
    )

    # Card 1: Margin utilized
    c1_color = _state_hex(margin_state_v2)
    avail_str = format_inr_indian(dash.available_margin) if dash else "—"
    used_str = format_inr_indian(dash.used_margin) if dash else "—"
    card1 = f"""
    <div style="{card_style_base} border-left: 4px solid {c1_color};">
        <div style="font-size: {FONT_KPI_SUB}px; opacity: 0.85; margin-bottom: 8px;">Margin utilized (Used / Total)</div>
        <div style="{kpi_value_style} color: {c1_color};" title="{html.escape(f'{margin_used_pct:.2f}%')}">{margin_used_pct:.2f}%</div>
        <div style="font-size: {FONT_KPI_SUB - 1}px; opacity: 0.9; margin-top: 8px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">Available: {avail_str}</div>
        <div style="font-size: {FONT_KPI_SUB - 1}px; opacity: 0.9; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">Used: {used_str}</div>
    </div>
    """

    # Card 2: Open Risk (with disclaimer when positions without SL)
    c2_color = _state_hex(open_risk_state_v2)
    open_risk_str = format_inr_indian(open_risk_total)
    risk_cap_str = format_inr_indian(risk_capital)
    open_risk_note = ""
    if without_sl_count > 0:
        open_risk_note = f'<div style="font-size: {FONT_CAPTION - 1}px; color: #eab308; margin-top: 8px;">Note: Open risk excludes positions without SL.</div>'
    card2 = f"""
    <div style="{card_style_base} border-left: 4px solid {c2_color};">
        <div style="font-size: {FONT_KPI_SUB}px; opacity: 0.85; margin-bottom: 8px;">Open Risk (SL-based)</div>
        <div style="{kpi_value_style} color: {c2_color};" title="{html.escape(open_risk_str)}">{open_risk_str}</div>
        <div style="font-size: {FONT_KPI_SUB - 1}px; opacity: 0.9; margin-top: 8px;">{open_risk_pct:.2f}% of capital</div>
        <div style="font-size: {FONT_KPI_SUB - 1}px; opacity: 0.9; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">Risk capital: {risk_cap_str}</div>
        {open_risk_note}
    </div>
    """

    # Card 3: Positions without SL
    c3_color = _state_hex(without_sl_state_v2)
    card3 = f"""
    <div style="{card_style_base} border-left: 4px solid {c3_color};">
        <div style="font-size: {FONT_KPI_SUB}px; opacity: 0.85; margin-bottom: 8px;">Positions without SL</div>
        <div style="font-size: {FONT_KPI}px; font-weight: 800; color: {c3_color}; line-height: 1.2;">{without_sl_count}</div>
        <div style="font-size: {FONT_KPI_SUB - 1}px; opacity: 0.9; margin-top: 8px;">Needs action</div>
    </div>
    """

    # Card 4: Daily realized PnL + Daily R (with progress bar)
    c4_color = _state_hex(daily_r_state_v2)
    daily_r_str = f"{today_summary.daily_R:+.2f}R"
    daily_pnl_str = format_inr_indian(today_summary.daily_realized_pnl)
    if today_summary.daily_R >= 0:
        bar_pct = 0
    else:
        bar_pct = min(100, (-today_summary.daily_R / DAILY_LOSS_LIMIT_R) * 100)
    card4 = f"""
    <div style="{card_style_base} border-left: 4px solid {c4_color};">
        <div style="font-size: {FONT_KPI_SUB}px; opacity: 0.85; margin-bottom: 8px;">Daily realized PnL + Daily R</div>
        <div style="{kpi_value_style} color: {c4_color};" title="{html.escape(daily_pnl_str)}">{daily_pnl_str}</div>
        <div style="font-size: {FONT_KPI_SUB - 1}px; opacity: 0.9; margin-top: 8px;">Daily R: {daily_r_str} (Limit: -{int(DAILY_LOSS_LIMIT_R)}R)</div>
        <div style="margin-top: 10px; height: 4px; background: rgba(255,255,255,0.1); border-radius: 2px; overflow: hidden;">
            <div style="height: 100%; width: {bar_pct}%; background: {c4_color}; transition: width 0.2s;"></div>
        </div>
    </div>
    """

    # Card 5: Guardrails Snapshot
    c_ok = _state_hex("GREEN")
    c_high = _state_hex("RED")
    c_near = _state_hex("AMBER")
    dot_open = c_ok if open_risk_label == "OK" else c_high
    dot_daily = c_ok if daily_loss_label == "OK" else (c_near if daily_loss_label == "NEAR" else c_high)
    dot_sl = c_ok if sl_label == "OK" else c_high
    card5 = f"""
    <div style="{card_style_base} border-left: 4px solid #6b7280;">
        <div style="font-size: {FONT_KPI_SUB}px; opacity: 0.85; margin-bottom: 10px;">Guardrails Snapshot</div>
        <div style="display: flex; align-items: center; gap: 8px; margin-bottom: 8px; font-size: {FONT_BASE}px;">
            <span style="width: 8px; height: 8px; border-radius: 50%; background: {dot_open};"></span> Open Risk: {open_risk_label}
        </div>
        <div style="display: flex; align-items: center; gap: 8px; margin-bottom: 8px; font-size: {FONT_BASE}px;">
            <span style="width: 8px; height: 8px; border-radius: 50%; background: {dot_daily};"></span> Daily Loss: {daily_loss_label}
        </div>
        <div style="display: flex; align-items: center; gap: 8px; font-size: {FONT_BASE}px;">
            <span style="width: 8px; height: 8px; border-radius: 50%; background: {dot_sl};"></span> SL Coverage: {sl_label}
        </div>
    </div>
    """

    kpi_cols = st.columns(5)
    for i, card_html in enumerate([card1, card2, card3, card4, card5]):
        with kpi_cols[i]:
            st.markdown(card_html, unsafe_allow_html=True)

    st.markdown("<br>", unsafe_allow_html=True)

    # ---------- 3) Main content: 2-column (70% table, 30% panels) ----------
    col_table, col_panels = st.columns([7, 3])

    with col_table:
        st.markdown(f"<span style='font-size: {FONT_SECTION}px; font-weight: 600;'>Open Positions</span>", unsafe_allow_html=True)
        st.caption("Risk-critical view. Focus on SL coverage and sizing.")
        # Callout: unprotected and partially protected positions (pop)
        if unprotected_list or partially_protected_list:
            unprot_symbols = ", ".join(p["symbol"] for p in unprotected_list[:8])
            if len(unprotected_list) > 8:
                unprot_symbols += f" (+{len(unprotected_list) - 8} more)"
            partial_symbols = ", ".join(p["symbol"] for p in partially_protected_list[:8])
            if len(partially_protected_list) > 8:
                partial_symbols += f" (+{len(partially_protected_list) - 8} more)"
            lines = []
            if unprotected_list:
                lines.append(f"<strong>{len(unprotected_list)} without SL</strong>: {unprot_symbols}")
            if partially_protected_list:
                lines.append(f"<strong>{len(partially_protected_list)} partially protected</strong>: {partial_symbols}")
            callout_body = " — ". join(lines) + ". Add or extend SL."
            st.markdown(
                f"""
                <div style="background: rgba(220, 38, 38, 0.15); border: 1px solid rgba(220, 38, 38, 0.4); border-radius: 10px; padding: {ROW_PADDING}px {PANEL_PADDING}px; margin-bottom: {ROW_PADDING}px; font-size: {FONT_CALLOUT}px;">
                    <span style="margin-right: 6px;">⚠</span>{callout_body}
                </div>
                """,
                unsafe_allow_html=True,
            )

        if not all_positions:
            st.info("No open positions.")
        else:
            # Build table rows; last column is delete (icon on hover). No Hedge? or Mode columns (display-only removal).
            col_headers = ["Exchange", "Symbol", "Side", "Position Qty", "Protected Qty", "Unprotected Qty", "Entry Price", "Stop Trigger", "Protection", "Risk (₹)", "Risk (%)", "Risk (R)", ""]
            table_rows = []
            for pos in all_positions:
                prot = pos["protection_source"]
                no_sl = prot == "NONE" and not pos["is_hedge"]
                is_hedge_row = pos["is_hedge"]
                unprot_qty = pos["unprotected_qty"]
                risk_r = pos.get("risk_r", 0.0)

                entry_str = f"₹{pos['entry_price']:.2f}" if pos["entry_price"] is not None else "—"
                stop_str = f"₹{pos['stop_trigger_price']:.2f}" if pos.get("stop_trigger_price") else "—"
                risk_rupees_str = "—" if no_sl else format_inr_indian(pos["risk_rupees"])
                risk_pct_str = "—" if no_sl else f"{pos['risk_pct_of_capital']:.2f}%"
                if no_sl:
                    risk_r_str = "—"
                else:
                    risk_r_str = f"{risk_r:.2f}R"
                    if risk_r > RISK_R_RED_THRESHOLD:
                        risk_r_str += " (High)"
                    elif risk_r > RISK_R_AMBER_THRESHOLD:
                        risk_r_str += " (Caution)"

                protection_display = prot
                if no_sl:
                    protection_display = "NONE ⚠"
                elif is_hedge_row:
                    protection_display = "HEDGE"

                unprot_display = f"{pos['unprotected_qty']:,} ⚠" if (unprot_qty > 0 and no_sl) else f"{pos['unprotected_qty']:,}"
                has_unprotected_exposure = unprot_qty > 0 and not is_hedge_row

                table_rows.append({
                    "Exchange": pos["exchange"],
                    "Symbol": pos["symbol"],
                    "Side": pos["side"],
                    "Position Qty": f"{pos['position_qty']:,}",
                    "Protected Qty": f"{pos['covered_qty']:,}",
                    "Unprotected Qty": unprot_display,
                    "Entry Price": entry_str,
                    "Stop Trigger": stop_str,
                    "Protection": protection_display,
                    "Risk (₹)": risk_rupees_str,
                    "Risk (%)": risk_pct_str,
                    "Risk (R)": risk_r_str,
                    "risk_r_val": risk_r,
                    "position_key": pos["position_key"],
                    "_unprotected_row": has_unprotected_exposure,
                })
            # HTML table: row hover, unprotected row tint, pills for Protection/Side/Risk (R)
            st.markdown(
                """
                <style>
                .pos-table-wrap { overflow-x: auto; margin-right: 0; max-width: 100%; }
                .pos-table { border-collapse: collapse; width: 100%; min-width: 900px; font-size: 14px; }
                .pos-table th, .pos-table td { padding: 10px 12px; text-align: left; border-bottom: 1px solid rgba(255,255,255,0.1); color: #d1d5db; white-space: nowrap; }
                .pos-table th { font-weight: 600; }
                .pos-table td:nth-child(2) { white-space: normal; min-width: 100px; }
                .pos-table tbody tr { transition: background 0.15s; }
                .pos-table tbody tr:hover { background: rgba(255,255,255,0.06); }
                .pos-table tbody tr.pos-row-unprotected { background: rgba(251,191,36,0.08); }
                .pos-table tbody tr.pos-row-unprotected:hover { background: rgba(251,191,36,0.12); }
                .pos-del-cell { width: 36px; text-align: right; }
                .pos-del-link { opacity: 0; transition: opacity 0.15s; color: #9ca3af; text-decoration: none; }
                .pos-del-link:hover { color: #f87171; }
                .pos-table tbody tr:hover .pos-del-link { opacity: 1; }
                </style>
                """,
                unsafe_allow_html=True,
            )
            thead = "<tr>" + "".join(f"<th>{html.escape(h)}</th>" for h in col_headers) + "</tr>"
            tbody_rows = []
            for row in table_rows:
                # Symbol and all numeric/text columns unchanged; Protection, Side, Risk (R) as HTML pills/colored
                protection_html = _protection_pill_html(row["Protection"])
                side_html = _side_pill_html(row["Side"])
                risk_r_html = _risk_r_cell_html(row["Risk (R)"], row["risk_r_val"])
                cells_with_html = [
                    (row["Exchange"], False),
                    (row["Symbol"], False),
                    (side_html, True),
                    (row["Position Qty"], False),
                    (row["Protected Qty"], False),
                    (row["Unprotected Qty"], False),
                    (row["Entry Price"], False),
                    (row["Stop Trigger"], False),
                    (protection_html, True),
                    (row["Risk (₹)"], False),
                    (row["Risk (%)"], False),
                    (risk_r_html, True),
                ]
                tr_class = ' class="pos-row-unprotected"' if row.get("_unprotected_row") else ""
                cell_htmls = []
                for c, is_html in cells_with_html:
                    if is_html:
                        cell_htmls.append(f"<td>{c}</td>")
                    else:
                        cell_htmls.append(f"<td>{html.escape(str(c))}</td>")
                del_key = row["position_key"]
                del_url = "?delete=" + quote(del_key, safe="")
                delete_cell = f'<td class="pos-del-cell"><a href="{html.escape(del_url)}" class="pos-del-link" title="Delete from database (excluded from calculations)">🗑</a></td>'
                tbody_rows.append(f"<tr{tr_class}>" + "".join(cell_htmls) + delete_cell + "</tr>")
            table_html = f'<table class="pos-table"><thead>{thead}</thead><tbody>' + "".join(tbody_rows) + "</tbody></table>"
            st.markdown(f'<div class="pos-table-wrap">{table_html}</div>', unsafe_allow_html=True)

    with col_panels:
        # Panel 1: Today Summary (with disclaimer when positions without SL)
        today_note = ""
        if without_sl_count > 0:
            today_note = f'<div style="font-size: {FONT_CAPTION - 1}px; color: #eab308; margin-top: 8px;">Note: Open risk excludes positions without SL.</div>'
        st.markdown(
            f"""
            <div style="border: 1px solid rgba(255,255,255,0.12); border-radius: 12px; padding: {PANEL_PADDING}px; margin-bottom: {ROW_PADDING}px; background: rgba(255,255,255,0.04);">
                <div style="font-size: {FONT_PANEL_TITLE}px; font-weight: 600; margin-bottom: 10px;">Today Summary</div>
                <div style="font-size: {FONT_PANEL_BODY}px; opacity: 0.9;">Trades closed today: <strong>{today_summary.trades_closed_today}</strong></div>
                <div style="font-size: {FONT_PANEL_BODY}px; opacity: 0.9;">Wins / Losses: <strong>{today_summary.wins_today} / {today_summary.losses_today}</strong></div>
                <div style="font-size: {FONT_PANEL_BODY}px; opacity: 0.9;">Daily realized PnL: <strong>{format_inr_indian(today_summary.daily_realized_pnl)}</strong></div>
                <div style="font-size: {FONT_PANEL_BODY}px; opacity: 0.9;">Daily R: <strong>{today_summary.daily_R:+.2f}R</strong></div>
                <div style="font-size: {FONT_PANEL_BODY}px; opacity: 0.9;">Consecutive losses: <strong>{today_summary.consecutive_losses}</strong></div>
                <div style="font-size: {FONT_PANEL_BODY}px; opacity: 0.9;">Total open risk: {format_inr_indian(open_risk_total)} ({open_risk_pct:.2f}%)</div>
                {today_note}
            </div>
            """,
            unsafe_allow_html=True,
        )

        # Panel 2: Quick Checks
        checks = []
        checks.append((_state_hex(without_sl_state_v2), f"Positions without SL: {without_sl_count}" + (" (needs action)" if without_sl_count > 0 else "")))
        if without_sl_count > 0:
            checks.append((_state_hex("RED"), "Open risk may be understated (SL missing)."))
        dl_label = daily_loss_guardrail_label(today_summary.daily_R)
        dc = _state_hex("GREEN") if dl_label == "OK" else (_state_hex("AMBER") if dl_label == "NEAR" else _state_hex("RED"))
        checks.append((dc, f"Daily loss: {dl_label}"))
        checks.append((_state_hex(open_risk_state_v2), f"Open risk: {'OK' if open_risk_label == 'OK' else 'HIGH'}"))
        checks.append((_state_hex(margin_state_v2), "Margin utilization"))
        if high_risk_r_count > 0:
            checks.append((_state_hex("AMBER"), f"High risk (R) positions: {high_risk_r_count}"))

        lines = "".join(
            f'<div style="display: flex; align-items: center; gap: 8px; margin-bottom: 8px; font-size: {FONT_PANEL_BODY}px;"><span style="width: 8px; height: 8px; border-radius: 50%; background: {c};"></span>{t}</div>'
            for c, t in checks
        )
        st.markdown(
            f"""
            <div style="border: 1px solid rgba(255,255,255,0.12); border-radius: 12px; padding: {PANEL_PADDING}px; margin-bottom: {ROW_PADDING}px; background: rgba(255,255,255,0.04);">
                <div style="font-size: {FONT_PANEL_TITLE}px; font-weight: 600; margin-bottom: 10px;">Quick Checks</div>
                {lines}
            </div>
            """,
            unsafe_allow_html=True,
        )

        # Panel 3: Discipline Nudge (smart engine)
        nudge_state = NudgeState(
            positions_without_sl=without_sl_count,
            positions_partially_protected=partially_protected_count,
            open_risk_total=open_risk_total,
            open_risk_pct=open_risk_pct,
            margin_utilized_pct=margin_used_pct,
            daily_realized_pnl=today_summary.daily_realized_pnl,
            daily_R=today_summary.daily_R,
            trades_closed_today=today_summary.trades_closed_today,
            wins_today=today_summary.wins_today,
            losses_today=today_summary.losses_today,
            consecutive_losses_today=today_summary.consecutive_losses,
            has_high_risk_r_position=high_risk_r_count > 0,
            last_trade_was_loss=today_summary.consecutive_losses > 0 and today_summary.trades_closed_today > 0,
        )
        nudge = compute_nudge(nudge_state)
        nudge_color = _state_hex("GREEN") if nudge.severity == "green" else (_state_hex("AMBER") if nudge.severity == "amber" else _state_hex("RED"))
        secondary_html = "".join(f"<li style='margin-bottom: 6px;'>{s}</li>" for s in nudge.secondary)
        if secondary_html:
            secondary_html = f"<ul style='margin: 10px 0 0 0; padding-left: 20px; font-size: {FONT_PANEL_BODY - 1}px; opacity: 0.9;'>{secondary_html}</ul>"
        st.markdown(
            f"""
            <div style="border: 1px solid rgba(255,255,255,0.12); border-radius: 12px; padding: {PANEL_PADDING}px; background: rgba(255,255,255,0.04); border-left: 4px solid {nudge_color};">
                <div style="font-size: {FONT_PANEL_TITLE}px; font-weight: 600; margin-bottom: 8px;">Discipline Nudge</div>
                <div style="font-size: {FONT_PANEL_BODY}px; opacity: 0.95;">{nudge.primary}</div>
                {secondary_html}
            </div>
            """,
            unsafe_allow_html=True,
        )
