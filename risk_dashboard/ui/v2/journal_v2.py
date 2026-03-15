"""
Journal V2: filter bar, summary metrics, trades table.
Uses analytics_service_v2 for data and R enrichment. Indian number formatting.
"""
from __future__ import annotations

import html
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, List, Optional, Set, Tuple
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import logging
import time
import streamlit as st

from risk_dashboard.journal.analytics_service_v2 import (
    EnrichedTrade,
    JournalSummary,
    get_enriched_trades_and_summary,
    get_journal_config,
    invalidate_journal_analytics_cache,
)
from risk_dashboard.journal.csv_import import import_executions_from_csv, xlsx_to_csv_string
from risk_dashboard.journal.trade_service import rebuild_trades_from_executions
from risk_dashboard.journal.db import init_journal_db
from risk_dashboard.journal.import_debug import get_import_debug_summary
from risk_dashboard.journal.settings import JOURNAL_DB_PATH
from risk_dashboard.ui.v2.theme import (
    FONT_BASE,
    FONT_CALLOUT,
    FONT_CAPTION,
    FONT_KPI,
    FONT_KPI_SUB,
    FONT_SECTION,
    PANEL_PADDING,
    ROW_PADDING,
)
from risk_dashboard.storage.deleted_positions import (
    add_deleted_position,
    build_position_key_from_trade_row,
)
from risk_dashboard.journal.repository import JournalRepository
from risk_dashboard.journal.recon_detection import get_recon_flags_for_open_trades
from risk_dashboard.ui.pages.journal import _render_plans_tab
from risk_dashboard.ui.widgets.date_range_filter import date_range_filter
from risk_dashboard.ui.widgets.margin_utilization import format_inr_indian
from risk_dashboard.ui.widgets.open_exposure import get_exposure_result

logger = logging.getLogger(__name__)

# Session state keys for Journal filters (committed = what drives analytics)
JOURNAL_DATE_FROM = "journal_v2_date_from"
JOURNAL_DATE_TO = "journal_v2_date_to"
JOURNAL_PRESET = "journal_v2_preset"
JOURNAL_SYMBOL = "journal_v2_symbol"
JOURNAL_STATUS = "journal_v2_status"
JOURNAL_PAGE = "journal_v2_page"
PAGE_SIZE = 50

PRESET_THIS_WEEK = "THIS_WEEK"
PRESET_THIS_MONTH = "THIS_MONTH"
PRESET_THIS_YEAR = "THIS_YEAR"
PRESET_CUSTOM = "CUSTOM"


def _today_ist() -> date:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Asia/Kolkata")).date()
    except Exception:
        return date.today()


def _start_of_week(d: date, week_start: str) -> date:
    """Monday = 0 in weekday(); week_start 'Monday' -> start is Monday."""
    w = d.weekday()
    if week_start and "mon" in week_start.lower():
        return d - timedelta(days=w)
    return d - timedelta(days=w)


def _preset_to_range(preset: str, today: date, week_start: str) -> tuple[date, date]:
    """Return (from_date, to_date) for preset. to_date is always today."""
    if preset == PRESET_THIS_WEEK:
        start = _start_of_week(today, week_start)
        return (start, today)
    if preset == PRESET_THIS_MONTH:
        return (date(today.year, today.month, 1), today)
    if preset == PRESET_THIS_YEAR:
        return (date(today.year, 1, 1), today)
    return (today, today)


def _set_date_range(from_date: date, to_date: date, preset: str) -> None:
    """Single function to update all three state variables together."""
    st.session_state[JOURNAL_DATE_FROM] = from_date.isoformat()
    st.session_state[JOURNAL_DATE_TO] = to_date.isoformat()
    st.session_state[JOURNAL_PRESET] = preset
    st.session_state[JOURNAL_PAGE] = 0


def _init_journal_state() -> None:
    if JOURNAL_DATE_FROM not in st.session_state:
        today = _today_ist()
        config = get_journal_config()
        week_start = config.get("week_start", "Monday")
        # Default preset = THIS_MONTH (most common)
        start, end = _preset_to_range(PRESET_THIS_MONTH, today, week_start)
        st.session_state[JOURNAL_DATE_FROM] = start.isoformat()
        st.session_state[JOURNAL_DATE_TO] = end.isoformat()
        st.session_state[JOURNAL_PRESET] = PRESET_THIS_MONTH
        st.session_state[JOURNAL_SYMBOL] = ""
        st.session_state[JOURNAL_STATUS] = "All"
        st.session_state[JOURNAL_PAGE] = 0
    if JOURNAL_V2_IMPORT_OPEN not in st.session_state:
        st.session_state[JOURNAL_V2_IMPORT_OPEN] = False
    if JOURNAL_OVERLAY_OPEN_TABLE not in st.session_state:
        st.session_state[JOURNAL_OVERLAY_OPEN_TABLE] = False
    if JOURNAL_OVERLAY_CLOSED_TABLE not in st.session_state:
        st.session_state[JOURNAL_OVERLAY_CLOSED_TABLE] = False
    if JOURNAL_OVERLAY_FILTER_KEY not in st.session_state:
        st.session_state[JOURNAL_OVERLAY_FILTER_KEY] = ""


def _format_holding_time(seconds: Optional[float]) -> str:
    if seconds is None:
        return "—"
    if seconds < 60:
        return f"{int(seconds)}s"
    if seconds < 3600:
        return f"{int(seconds // 60)}m"
    if seconds < 86400:
        return f"{seconds / 3600:.1f}h"
    return f"{seconds / 86400:.1f}d"


# Readable entry datetime for table display (e.g. "18 Feb 09:30"). Display only.
_MONTH_NAMES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _format_entry_datetime(entry_ts: str) -> str:
    """Format entry_time for fast scanning: 'DD MMM HH:MM'. Does not change stored values."""
    if not (entry_ts or "").strip():
        return "—"
    s = entry_ts.strip()
    if len(s) >= 16 and s[4] == "-" and s[7] == "-":
        try:
            y, m, d = int(s[:4]), int(s[5:7]), int(s[8:10])
            if 1 <= m <= 12:
                month_str = _MONTH_NAMES[m - 1]
                time_part = s[11:16] if len(s) >= 16 else "—"
                return f"{d} {month_str} {time_part}"
        except (ValueError, IndexError):
            pass
    if len(s) >= 10:
        return s[:10] + (" " + s[11:16] if len(s) >= 16 else "")
    return s or "—"


# Shared pill base (consistent shape/size); only color varies by type
_DIRECTION_PILL_BASE = "padding:2px 8px;border-radius:12px;font-size:0.8em;display:inline-block;text-align:center;"


def _direction_display(direction: str, is_hedge: bool = False) -> str:
    """Return HTML for direction pill. HEDGE = muted neutral; LONG = muted green; SHORT = muted red. UI only."""
    if is_hedge:
        return (
            f'<span style="{_DIRECTION_PILL_BASE}'
            'background:rgba(120,120,120,0.15);color:#9aa0a6;border:1px solid rgba(120,120,120,0.25);">'
            "HEDGE</span>"
        )
    d = (direction or "LONG").strip().upper()
    if d == "LONG":
        return (
            f'<span style="{_DIRECTION_PILL_BASE}'
            'background:rgba(34,197,94,0.15);color:#4ade80;border:1px solid rgba(34,197,94,0.25);">'
            "↑ LONG</span>"
        )
    return (
        f'<span style="{_DIRECTION_PILL_BASE}'
        'background:rgba(239,68,68,0.15);color:#f87171;border:1px solid rgba(239,68,68,0.25);">'
        "↓ SHORT</span>"
    )


def _pnl_display(pnl_str: str, pnl_val: Optional[float]) -> str:
    """Return HTML for PnL with color (green positive, red negative). No calculation change."""
    if pnl_val is None:
        return pnl_str
    if pnl_val > 0:
        return f'<span style="color:#16a34a;">{html.escape(pnl_str)}</span>'
    if pnl_val < 0:
        return f'<span style="color:#dc2626;">{html.escape(pnl_str)}</span>'
    return html.escape(pnl_str)


@st.dialog("Remove trade from system")
def _confirm_delete_trade_modal(position_key: str) -> None:
    st.warning(
        "This trade will be **permanently removed from the system** and excluded from Journal and Control Center. "
        "It will not reappear after sync. A new position in the same instrument will show until you delete it again."
    )
    if st.button("Remove from system", type="primary", key="jv2_confirm_delete_trade"):
        add_deleted_position(position_key)
        if JOURNAL_DELETE_KEY in st.session_state:
            del st.session_state[JOURNAL_DELETE_KEY]
        st.rerun()
    if st.button("Cancel", key="jv2_cancel_delete_trade"):
        if JOURNAL_DELETE_KEY in st.session_state:
            del st.session_state[JOURNAL_DELETE_KEY]
        st.rerun()


# Session state key for delete modal
JOURNAL_DELETE_KEY = "journal_delete_key"  # position_key or None

# Session state key for import panel visibility
JOURNAL_V2_IMPORT_OPEN = "journal_v2_import_open"

# Session state key for last import result (V2)
JOURNAL_V2_LAST_IMPORT = "journal_v2_last_import"

# Session state keys for table-level overlay (UI only; no row-wise expansion)
JOURNAL_OVERLAY_OPEN_TABLE = "journal_v2_overlay_open_table"
JOURNAL_OVERLAY_CLOSED_TABLE = "journal_v2_overlay_closed_table"
# When filters change, overlay is closed so it does not reopen with stale data or on nav
JOURNAL_OVERLAY_FILTER_KEY = "journal_v2_overlay_filter_key"
# Cache for heavy Journal-only data so overlay open/close does not recompute (same filter key)
JOURNAL_CACHED_FILTER_KEY = "journal_v2_cached_filter_key"
JOURNAL_CACHED_FLAG_MAP = "journal_v2_cached_flag_map"
JOURNAL_CACHED_HEDGE_SYMBOLS = "journal_v2_cached_hedge_symbols"


# Symbols used for post-upload verification
_UPLOAD_VERIFY_SYMBOLS = [
    "CRUDEOILM26MARFUT",
    "NIFTY2631024000CE",
    "BANKNIFTY26MAR60000CE",
    "NIFTY2630224200PE",
]


def _render_journal_v2_import_panel(repo: JournalRepository) -> None:
    """Compact import panel: file uploader, Import and rebuild button, result summary + verification."""
    db_path = str(JOURNAL_DB_PATH.resolve())
    st.caption("Use this to import historic broker tradebook files and rebuild journal trades. CSV/XLSX supported.")
    st.caption(f"**Active DB:** `{db_path}`")
    if JOURNAL_V2_LAST_IMPORT in st.session_state:
        last = st.session_state[JOURNAL_V2_LAST_IMPORT]
        if last.get("error"):
            st.error(f"**Import failed:** {last['error']}")
        else:
            inserted = last.get("inserted", 0)
            skipped = last.get("debug", {}).get("skipped_duplicate", 0)
            trades_upserted = last.get("trades_upserted", 0)
            errors = last.get("errors", [])
            filename = last.get("filename", "")
            file_type = last.get("file_type", "")
            parsed = last.get("parsed", 0)
            st.success(
                f"**Result:** {inserted} rows inserted, {skipped} skipped (duplicates), {trades_upserted} trades rebuilt."
            )
            st.caption(f"File: {filename} ({file_type}) — {parsed} rows parsed. Importer: import_executions_from_csv → rebuild_trades_from_executions.")
            if errors:
                with st.expander("Import errors (first 5)", expanded=False):
                    for err in (errors[:5]):
                        st.caption(err)
                    if len(errors) > 5:
                        st.caption(f"... and {len(errors) - 5} more")
            verification = last.get("verification")
            if verification:
                with st.expander("Upload verification (DB state after import)", expanded=True):
                    st.caption(f"**DB path:** `{verification.get('db_path', '')}`")
                    st.caption(f"**Executions by source:** {verification.get('by_source', {})}")
                    st.caption(f"**Rows with trade_id set:** {verification.get('trade_id_not_null_count', 0)}")
                    st.markdown("**Per-symbol (csv_import / kite rows, BUY, SELL, net):**")
                    for sym, data in verification.get("per_symbol", {}).items():
                        st.caption(
                            f"  {sym}: csv_import={data.get('csv_import_rows', 0)} kite={data.get('kite_rows', 0)} "
                            f"BUY={data.get('buy_total', 0)} SELL={data.get('sell_total', 0)} net={data.get('net_qty', 0)}"
                        )
        if st.button("Clear result", key="jv2_clear_last_import"):
            del st.session_state[JOURNAL_V2_LAST_IMPORT]
            st.rerun()

    file = st.file_uploader(
        "Choose CSV or Excel",
        type=["csv", "xlsx"],
        key="jv2_csv_upload",
        label_visibility="collapsed",
    )
    if file is None:
        return

    raw = file.read()
    if file.name and file.name.lower().endswith(".xlsx"):
        try:
            content = xlsx_to_csv_string(raw)
        except ImportError:
            st.error("Install openpyxl for XLSX: pip install openpyxl")
            content = None
        except Exception as e:
            st.error(f"Could not read Excel: {e}")
            content = None
    else:
        content = raw.decode("utf-8-sig", errors="replace")

    if content is None:
        return

    line_count = max(0, len(content.strip().splitlines()) - 1)
    st.caption(f"{file.name} — {line_count} rows.")

    if st.button("Import and rebuild", type="primary", key="jv2_import_btn"):
        filename = file.name or "unknown"
        file_type = "xlsx" if (filename and filename.lower().endswith(".xlsx")) else "csv"
        logger.info(
            "jv2_import: started filename=%s file_type=%s db_path=%s",
            filename, file_type, db_path,
        )
        init_journal_db()
        progress_bar = st.progress(0.0, text="Importing…")
        status_el = st.empty()

        def on_progress(current: int, total: int, inserted: int) -> None:
            if total:
                progress_bar.progress(min(1.0, current / total), text=f"Row {current}/{total} — {inserted} inserted")
            status_el.caption(f"Row {current}/{total} — **{inserted}** inserted.")

        try:
            parsed, inserted, errors, debug = import_executions_from_csv(
                content, repo=repo, progress_callback=on_progress, file_name=filename
            )
            progress_bar.progress(1.0, text="Building trades…")
            status_el.caption("Grouping into trades…")
            _, trades_upserted, build_errors = rebuild_trades_from_executions(repo=repo)
            errors = list(errors) + build_errors
            logger.info(
                "jv2_import: import done parsed=%s inserted=%s skipped_duplicate=%s rebuild_done trades=%s",
                parsed, inserted, debug.get("skipped_duplicate", 0), trades_upserted,
            )
            invalidate_journal_analytics_cache()
            # Immediate post-upload verification (same request, so we see if insert landed)
            verification = get_import_debug_summary(_UPLOAD_VERIFY_SYMBOLS)
            logger.info(
                "jv2_import: verification after upload by_source=%s trade_id_not_null=%s",
                verification.get("by_source"), verification.get("trade_id_not_null_count"),
            )
            st.session_state[JOURNAL_V2_LAST_IMPORT] = {
                "filename": filename,
                "file_type": file_type,
                "parsed": parsed,
                "inserted": inserted,
                "trades_upserted": trades_upserted,
                "errors": errors,
                "debug": debug,
                "verification": verification,
            }
            st.toast(f"Done: {inserted} executions, {trades_upserted} trades rebuilt")
        except Exception as e:
            verification = get_import_debug_summary(_UPLOAD_VERIFY_SYMBOLS)
            st.session_state[JOURNAL_V2_LAST_IMPORT] = {
                "error": str(e),
                "errors": [],
                "filename": filename,
                "file_type": file_type,
                "inserted": 0,
                "trades_upserted": 0,
                "debug": {},
                "verification": verification,
            }
        st.rerun()


def _recon_position_key(trade: Any) -> str:
    """Same key as recon_detection for matching trade to flag."""
    ex = (getattr(trade, "exchange", None) or "").strip()
    sym = (getattr(trade, "tradingsymbol", None) or "").strip()
    prod = (getattr(trade, "product", None) or "").strip()
    return f"{ex}|{sym}|{prod}"


def _row_background_from_flag(flag: Optional[dict]) -> str:
    """Return subtle CSS background for alert state. UI only."""
    if not flag:
        return "transparent"
    flag_type = (flag.get("flag_type") or "").strip().upper()
    if flag_type in ("QUANTITY_MISMATCH", "JOURNAL_OPEN_MISSING_IN_BROKER"):
        return "rgba(239,68,68,0.08)"
    return "rgba(245,158,11,0.08)"


def _alert_reason_display(flag: Optional[dict]) -> str:
    """Human-readable alert reason from flag. UI only."""
    if not flag:
        return ""
    flag_type = flag.get("flag_type") or "MISMATCH"
    if flag_type == "JOURNAL_OPEN_MISSING_IN_BROKER":
        return "Journal shows open position but broker does not (recon mismatch)."
    if flag_type == "BROKER_OPEN_MISSING_IN_JOURNAL":
        return "Broker shows position not in journal (recon mismatch)."
    if flag_type == "QUANTITY_MISMATCH":
        return "Quantity mismatch between journal and broker."
    return f"Recon: {flag_type}"


def _hedge_symbols_from_exposure() -> Set[Tuple[str, str]]:
    """Build set of (exchange, tradingsymbol) for positions marked as hedge. Uses same data as Control Center."""
    result = get_exposure_result()
    if result is None:
        return set()
    out: Set[Tuple[str, str]] = set()
    for pos in result.protected_positions + result.unprotected_positions:
        if pos.is_hedge:
            ex = (pos.exchange or "").strip()
            sym = (pos.tradingsymbol or "").strip()
            if ex and sym:
                out.add((ex, sym))
    return out


# Gridlines for Journal tables (dark theme, subtle borders)
_JOURNAL_TABLE_CSS = """
<style>
.journal-table { border-collapse: collapse; width: 100%; font-size: 14px; }
.journal-table th, .journal-table td { padding: 8px 10px; text-align: left; border: 1px solid rgba(255,255,255,0.12); color: #d1d5db; }
.journal-table th { font-weight: 600; background: rgba(255,255,255,0.06); }
.journal-table tbody tr:hover { background: rgba(255,255,255,0.04); }
.journal-table-wrap { overflow-x: auto; margin-right: 0; }
</style>
"""


def _render_open_trades_compact(
    open_enriched: List[EnrichedTrade],
    row_fn: Any,
    flag_map: Optional[dict] = None,
    hedge_symbols: Optional[Set[Tuple[str, str]]] = None,
) -> None:
    """Open trades: compact table — Entry, Symbol, Direction, Qty, Avg entry. Table-level expand opens overlay. UI only."""
    flag_map = flag_map or {}
    hedge_symbols = hedge_symbols or set()
    col_title, col_expand = st.columns([6, 0.35])
    with col_title:
        st.markdown("**Open trades**")
    with col_expand:
        if st.button("⤢", key="jv2_open_table_expand", help="Expand table"):
            st.session_state[JOURNAL_OVERLAY_OPEN_TABLE] = True
            st.session_state[JOURNAL_OVERLAY_CLOSED_TABLE] = False
            st.rerun()
    st.markdown(_JOURNAL_TABLE_CSS, unsafe_allow_html=True)
    headers = ["Entry", "Symbol", "Direction", "Qty", "Avg entry"]
    thead = "<tr>" + "".join(f"<th>{html.escape(h)}</th>" for h in headers) + "</tr>"
    tbody_rows = []
    for e in open_enriched:
        row = row_fn(e)
        t = e.trade
        rkey = _recon_position_key(t)
        flag = flag_map.get(rkey)
        ex = (getattr(t, "exchange", None) or "").strip()
        sym = (getattr(t, "tradingsymbol", None) or "").strip()
        is_hedge = (ex, sym) in hedge_symbols
        direction_html = _direction_display(row["Direction"], is_hedge=is_hedge)
        bg = _row_background_from_flag(flag)
        tr_style = f' style="background:{bg};"' if bg != "transparent" else ""
        cells = [
            html.escape(str(row.get("Entry", "—"))),
            html.escape(str(row["Symbol"] or "")),
            direction_html,
            html.escape(str(row.get("Qty", "") or "")),
            html.escape(str(row.get("Avg entry", "—") or "—")),
        ]
        td0 = f"<td>{cells[0]}</td>"
        td1 = f"<td>{cells[1]}</td>"
        td2 = f"<td>{cells[2]}</td>"
        td3 = f"<td>{cells[3]}</td>"
        td4 = f"<td>{cells[4]}</td>"
        tbody_rows.append(f'<tr{tr_style}>{td0}{td1}{td2}{td3}{td4}</tr>')
    table_html = f'<table class="journal-table"><thead>{thead}</thead><tbody>' + "".join(tbody_rows) + "</tbody></table>"
    st.markdown(f'<div class="journal-table-wrap">{table_html}</div>', unsafe_allow_html=True)


# CSS for scrollable content area inside dialogs + gridlines for overlay tables
_OVERLAY_DIALOG_CSS = """
<style>
.journal-overlay-inner { max-height: 80vh; overflow: auto; }
.journal-table { border-collapse: collapse; width: 100%; font-size: 14px; }
.journal-table th, .journal-table td { padding: 8px 10px; text-align: left; border: 1px solid rgba(255,255,255,0.12); color: #d1d5db; }
.journal-table th { font-weight: 600; background: rgba(255,255,255,0.06); }
.journal-table tbody tr:hover { background: rgba(255,255,255,0.04); }
.journal-table-wrap { overflow-x: auto; margin-right: 0; }
</style>
"""


@st.dialog("Open trades — detailed view", width="large")
def _open_trades_overlay(
    open_enriched: List[EnrichedTrade],
    row_fn: Any,
    flag_map: Optional[dict],
    hedge_symbols: Set[Tuple[str, str]],
) -> None:
    """Overlay: compact columns + Expiry date, Segment, delete. No new API calls. UI only."""
    st.markdown(_OVERLAY_DIALOG_CSS, unsafe_allow_html=True)
    st.markdown('<div class="journal-overlay-inner">', unsafe_allow_html=True)
    flag_map = flag_map or {}
    if not open_enriched:
        st.caption("No open trades.")
        if st.button("Close", key="jv2_overlay_open_close"):
            st.session_state[JOURNAL_OVERLAY_OPEN_TABLE] = False
            st.session_state[JOURNAL_OVERLAY_CLOSED_TABLE] = False
            st.rerun()
        st.markdown("</div>", unsafe_allow_html=True)
        return
    headers = ["Entry", "Symbol", "Direction", "Qty", "Avg entry", "Expiry date", "Segment", ""]
    w = [1.1, 2, 0.9, 0.5, 1, 1, 0.8, 0.35]
    hcols = st.columns(w)
    for i, h in enumerate(headers):
        with hcols[i]:
            st.markdown(f"**{h}**")
    for e in open_enriched:
        row = row_fn(e)
        t = e.trade
        trade_id = t.id
        ex = (getattr(t, "exchange", None) or "").strip()
        sym = (getattr(t, "tradingsymbol", None) or "").strip()
        is_hedge = (ex, sym) in hedge_symbols
        direction_html = _direction_display(row["Direction"], is_hedge=is_hedge)
        cols = st.columns(w)
        with cols[0]:
            st.write(row.get("Entry", "—"))
        with cols[1]:
            st.write(row["Symbol"])
        with cols[2]:
            st.markdown(direction_html, unsafe_allow_html=True)
        with cols[3]:
            st.write(row.get("Qty", ""))
        with cols[4]:
            st.write(row.get("Avg entry", "—"))
        with cols[5]:
            st.write(row.get("Expiry date", "—"))
        with cols[6]:
            st.write(row.get("Segment", "—"))
        with cols[7]:
            position_key = build_position_key_from_trade_row(t)
            if st.button("✕", key=f"jv2_overlay_del_{trade_id}", help="Delete trade"):
                st.session_state[JOURNAL_DELETE_KEY] = position_key
                st.session_state[JOURNAL_OVERLAY_OPEN_TABLE] = False
                st.session_state[JOURNAL_OVERLAY_CLOSED_TABLE] = False
                st.rerun()
    st.markdown("")
    if st.button("Close", key="jv2_overlay_open_close"):
        st.session_state[JOURNAL_OVERLAY_OPEN_TABLE] = False
        st.session_state[JOURNAL_OVERLAY_CLOSED_TABLE] = False
        st.rerun()
    st.markdown("</div>", unsafe_allow_html=True)


@st.dialog("Closed trades — detailed view", width="large")
def _closed_trades_overlay(
    closed_enriched: List[EnrichedTrade],
    row_fn: Any,
    hedge_symbols: Set[Tuple[str, str]],
) -> None:
    """Overlay: compact columns + Expiry date, Closed reason, Closed at, Segment, Avg entry, Avg exit, delete. UI only."""
    st.markdown(_OVERLAY_DIALOG_CSS, unsafe_allow_html=True)
    st.markdown('<div class="journal-overlay-inner">', unsafe_allow_html=True)
    if not closed_enriched:
        st.caption("No closed trades.")
        if st.button("Close", key="jv2_overlay_closed_close"):
            st.session_state[JOURNAL_OVERLAY_CLOSED_TABLE] = False
            st.session_state[JOURNAL_OVERLAY_OPEN_TABLE] = False
            st.rerun()
        st.markdown("</div>", unsafe_allow_html=True)
        return
    headers = ["Entry", "Symbol", "Direction", "Qty", "PnL (₹)", "R", "Holding", "Expiry date", "Closed reason", "Closed at", "Segment", "Avg entry", "Avg exit", ""]
    w = [1, 1.6, 0.8, 0.5, 0.9, 0.7, 0.6, 0.9, 0.9, 1, 0.7, 0.8, 0.8, 0.35]
    hcols = st.columns(w)
    for i, h in enumerate(headers):
        with hcols[i]:
            st.markdown(f"**{h}**")
    for e in closed_enriched:
        row = row_fn(e)
        t = e.trade
        pnl_val = t.realized_pnl if getattr(t, "realized_pnl", None) is not None else None
        pnl_html = _pnl_display(row["PnL (₹)"], pnl_val)
        ex = (getattr(t, "exchange", None) or "").strip()
        sym = (getattr(t, "tradingsymbol", None) or "").strip()
        direction_html = _direction_display(row["Direction"], is_hedge=(ex, sym) in hedge_symbols)
        cols = st.columns(w)
        with cols[0]:
            st.write(row.get("Entry", "—"))
        with cols[1]:
            st.write(row["Symbol"])
        with cols[2]:
            st.markdown(direction_html, unsafe_allow_html=True)
        with cols[3]:
            st.write(row.get("Qty", ""))
        with cols[4]:
            st.markdown(pnl_html, unsafe_allow_html=True)
        with cols[5]:
            st.write(row["R"])
        with cols[6]:
            st.write(row.get("Holding", "—"))
        with cols[7]:
            st.write(row.get("Expiry date", "—"))
        with cols[8]:
            st.write(row.get("Closed reason", "—"))
        with cols[9]:
            st.write(row.get("Closed at", "—"))
        with cols[10]:
            st.write(row.get("Segment", "—"))
        with cols[11]:
            st.write(row.get("Avg entry", "—"))
        with cols[12]:
            st.write(row.get("Avg exit", "—"))
        with cols[13]:
            if st.button("✕", key=f"jv2_overlay_closed_del_{t.id}", help="Delete trade"):
                position_key = build_position_key_from_trade_row(t)
                st.session_state[JOURNAL_DELETE_KEY] = position_key
                st.session_state[JOURNAL_OVERLAY_CLOSED_TABLE] = False
                st.session_state[JOURNAL_OVERLAY_OPEN_TABLE] = False
                st.rerun()
    st.markdown("")
    if st.button("Close", key="jv2_overlay_closed_close"):
        st.session_state[JOURNAL_OVERLAY_CLOSED_TABLE] = False
        st.session_state[JOURNAL_OVERLAY_OPEN_TABLE] = False
        st.rerun()
    st.markdown("</div>", unsafe_allow_html=True)


def _display_row_from_enriched(e: EnrichedTrade) -> dict:
    """Map EnrichedTrade → flat row dict for compact and expanded tables. Symbol unchanged from data."""
    t = e.trade
    entry_ts = t.entry_time or ""
    exit_ts = t.exit_time or ""
    entry_date = entry_ts[:10] if len(entry_ts) >= 10 else ""
    entry_time_str = entry_ts[11:19] if len(entry_ts) > 11 else (entry_ts or "—")
    exit_time_str = exit_ts[11:19] if len(exit_ts) > 11 else ("—" if t.status == "OPEN" else "—")
    qty = abs(t.net_quantity) if t.status == "OPEN" else (t.total_entry_qty or 0)
    avg_entry = t.avg_entry_price
    avg_exit = t.avg_exit_price if t.avg_exit_price is not None else None
    pnl_str = format_inr_indian(t.realized_pnl) if t.realized_pnl is not None else "—"
    r_str = "—"
    if e.r_multiple_c is not None:
        r_str = f"{e.r_multiple_c:+.2f}R(c)"
    elif e.r_multiple is not None:
        r_str = f"{e.r_multiple:+.2f}R(c)"
    holding = _format_holding_time(e.holding_time_seconds)
    status_display = t.status
    if t.status == "CLOSED" and getattr(t, "closed_reason", None) == "EXPIRED":
        status_display = "CLOSED (expired)"
    expiry_val = getattr(t, "computed_expiry_date", None) or getattr(t, "expiry_date", None)
    expiry_display = (expiry_val[:10] if expiry_val and len(expiry_val) >= 10 else (expiry_val or "—"))
    segment_display = getattr(t, "segment", None) or "—"
    closed_reason_display = getattr(t, "closed_reason", None) or "—"
    closed_at_raw = getattr(t, "closed_at", None)
    closed_at_display = (closed_at_raw[:19].replace("T", " ") if closed_at_raw and len(closed_at_raw) >= 19 else (closed_at_raw or "—"))
    return {
        "Date": entry_date,
        "Symbol": t.tradingsymbol,
        "Direction": t.direction,
        "Qty": qty,
        "Entry": _format_entry_datetime(entry_ts),
        "Entry time": entry_time_str,
        "Exit time": exit_time_str,
        "Avg entry": format_inr_indian(avg_entry),
        "Avg exit": format_inr_indian(avg_exit) if avg_exit is not None else "—",
        "PnL (₹)": pnl_str,
        "R": r_str,
        "Holding": holding,
        "Status": status_display,
        "Expiry date": expiry_display,
        "Segment": segment_display,
        "Closed reason": closed_reason_display,
        "Closed at": closed_at_display,
    }


@st.fragment
def _journal_trades_fragment(
    open_enriched: List[EnrichedTrade],
    closed_enriched: List[EnrichedTrade],
    date_from: str,
    date_to: str,
    status_filter: str,
    symbol_contains: Optional[str],
) -> None:
    """Trades section (open + closed tables + overlays) as a fragment to limit reruns."""
    # Reset overlay when filters change; store key when overlay is open so it does not reopen on nav
    _filter_key = f"{date_from}|{date_to}|{status_filter}|{symbol_contains or ''}"
    _stored_key = st.session_state.get(JOURNAL_OVERLAY_FILTER_KEY) or ""
    _overlay_open = st.session_state.get(JOURNAL_OVERLAY_OPEN_TABLE) or st.session_state.get(
        JOURNAL_OVERLAY_CLOSED_TABLE
    )
    if _overlay_open:
        if _stored_key and _filter_key != _stored_key:
            st.session_state[JOURNAL_OVERLAY_OPEN_TABLE] = False
            st.session_state[JOURNAL_OVERLAY_CLOSED_TABLE] = False
        else:
            st.session_state[JOURNAL_OVERLAY_FILTER_KEY] = _filter_key

    # Delete-from-system confirmation (session state)
    pending_delete_key = st.session_state.get(JOURNAL_DELETE_KEY)
    if pending_delete_key:
        _confirm_delete_trade_modal(pending_delete_key)

    # Recon flags and hedge symbols: reuse cache when only overlay state changed (same filter key)
    _cached_key = st.session_state.get(JOURNAL_CACHED_FILTER_KEY) or ""
    if _cached_key == _filter_key:
        flag_map = st.session_state.get(JOURNAL_CACHED_FLAG_MAP) or {}
        _hedge_list = st.session_state.get(JOURNAL_CACHED_HEDGE_SYMBOLS) or []
        hedge_symbols = set(tuple(p) for p in _hedge_list)
        st.session_state.setdefault("v2_perf_report", {})["journal_recon_hedge_cache_hit"] = True
    else:
        _t1 = time.perf_counter()
        flag_map = get_recon_flags_for_open_trades()
        _t2 = time.perf_counter()
        hedge_symbols = _hedge_symbols_from_exposure()
        _t3 = time.perf_counter()
        st.session_state.setdefault("v2_perf_report", {})["journal_recon_hedge_cache_hit"] = False
        st.session_state.setdefault("v2_perf_report", {})["journal_recon_flags_db_s"] = round(
            _t2 - _t1, 3
        )
        st.session_state.setdefault("v2_perf_report", {})["journal_hedge_exposure_path_s"] = round(
            _t3 - _t2, 3
        )
        logger.info(
            "V2_PERF Journal recon+hedge: recon_flags_db=%.3fs hedge_via_exposure=%.3fs",
            _t2 - _t1,
            _t3 - _t2,
        )
        st.session_state[JOURNAL_CACHED_FILTER_KEY] = _filter_key
        st.session_state[JOURNAL_CACHED_FLAG_MAP] = flag_map
        st.session_state[JOURNAL_CACHED_HEDGE_SYMBOLS] = [list(p) for p in hedge_symbols]

    # Open trades: compact table + table-level expand → overlay
    if not open_enriched:
        st.markdown("**Open trades**")
        st.caption("No open trades in this range.")
    else:
        _render_open_trades_compact(
            open_enriched, _display_row_from_enriched, flag_map, hedge_symbols=hedge_symbols
        )
        if st.session_state.get(JOURNAL_OVERLAY_OPEN_TABLE):
            _open_trades_overlay(
                open_enriched, _display_row_from_enriched, flag_map, hedge_symbols
            )

    st.markdown("")

    # Closed trades: compact table + table-level expand → overlay
    if not closed_enriched:
        st.markdown("**Closed trades**")
        st.caption("No closed trades in this range.")
    else:
        total_closed = len(closed_enriched)
        page = st.session_state.get(JOURNAL_PAGE, 0)
        total_pages = max(1, (total_closed + PAGE_SIZE - 1) // PAGE_SIZE)
        start = page * PAGE_SIZE
        end = min(start + PAGE_SIZE, total_closed)
        page_enriched = closed_enriched[start:end]
        # Section header with expand icon at top-right
        col_ct, col_ce = st.columns([6, 0.35])
        with col_ct:
            st.markdown("**Closed trades**")
        with col_ce:
            if st.button("⤢", key="jv2_closed_table_expand", help="Expand table"):
                st.session_state[JOURNAL_OVERLAY_CLOSED_TABLE] = True
                st.session_state[JOURNAL_OVERLAY_OPEN_TABLE] = False
                st.rerun(scope="fragment")
        # Compact table: Entry, Symbol, Direction, Qty, PnL, R, Holding (gridlines)
        st.markdown(_JOURNAL_TABLE_CSS, unsafe_allow_html=True)
        headers_c = ["Entry", "Symbol", "Direction", "Qty", "PnL (₹)", "R", "Holding"]
        thead_c = "<tr>" + "".join(f"<th>{html.escape(h)}</th>" for h in headers_c) + "</tr>"
        tbody_c = []
        for e in page_enriched:
            row = _display_row_from_enriched(e)
            t = e.trade
            pnl_val = t.realized_pnl if getattr(t, "realized_pnl", None) is not None else None
            pnl_html = _pnl_display(row["PnL (₹)"], pnl_val)
            ex = (getattr(t, "exchange", None) or "").strip()
            sym = (getattr(t, "tradingsymbol", None) or "").strip()
            direction_html = _direction_display(row["Direction"], is_hedge=(ex, sym) in hedge_symbols)
            cells_c = [
                html.escape(str(row.get("Entry", "—"))),
                html.escape(str(row["Symbol"] or "")),
                direction_html,
                html.escape(str(row.get("Qty", "") or "")),
                pnl_html,
                html.escape(str(row.get("R", "—") or "—")),
                html.escape(str(row.get("Holding", "—") or "—")),
            ]
            td0 = f"<td>{cells_c[0]}</td>"
            td1 = f"<td>{cells_c[1]}</td>"
            td2 = f"<td>{cells_c[2]}</td>"
            td3 = f"<td>{cells_c[3]}</td>"
            td4 = f"<td>{cells_c[4]}</td>"
            td5 = f"<td>{cells_c[5]}</td>"
            td6 = f"<td>{cells_c[6]}</td>"
            tbody_c.append(f"<tr>{td0}{td1}{td2}{td3}{td4}{td5}{td6}</tr>")
        table_c_html = f'<table class="journal-table"><thead>{thead_c}</thead><tbody>' + "".join(tbody_c) + "</tbody></table>"
        st.markdown(f'<div class="journal-table-wrap">{table_c_html}</div>', unsafe_allow_html=True)
        if total_pages > 1:
            prev_col, mid_col, next_col = st.columns([1, 4, 1])
            with prev_col:
                if st.button("← Prev", key="jv2_prev", disabled=(page == 0)):
                    st.session_state[JOURNAL_PAGE] = page - 1
                    st.rerun(scope="fragment")
            with next_col:
                if st.button("Next →", key="jv2_next", disabled=(page >= total_pages - 1)):
                    st.session_state[JOURNAL_PAGE] = page + 1
                    st.rerun(scope="fragment")
            st.caption(f"Showing {start + 1}–{end} of {total_closed} closed trades")
        if st.session_state.get(JOURNAL_OVERLAY_CLOSED_TABLE):
            _closed_trades_overlay(
                closed_enriched, _display_row_from_enriched, hedge_symbols
            )


def render_journal_v2() -> None:
    _init_journal_state()
    today = _today_ist()
    config = get_journal_config()
    week_start = config.get("week_start", "Monday")

    # ----- Filter row: [Date] [Symbol] [Status] [Reset] ... [Upload] (no duplicate Save/Refresh; global ones remain in app bar) -----
    st.markdown("<div style='margin-bottom: 6px;'></div>", unsafe_allow_html=True)
    col_filters, col_upload = st.columns([4, 0.4])
    with col_filters:
        col_btn, col_symbol, col_status, col_reset = st.columns([2, 1.5, 1, 0.35])
        with col_btn:
            from_s = st.session_state.get(JOURNAL_DATE_FROM, today.isoformat())
            to_s = st.session_state.get(JOURNAL_DATE_TO, today.isoformat())

            def _on_date_range_final(from_date: date, to_date: date) -> None:
                _set_date_range(from_date, to_date, PRESET_CUSTOM)
                st.rerun()

            date_range_filter(
                value_from=from_s,
                value_to=to_s,
                onChangeFinal=_on_date_range_final,
                week_start=week_start,
                today=today,
                session_key_prefix="jv2_dr",
            )
        with col_symbol:
            symbol = st.text_input(
                "Symbol",
                value=st.session_state.get(JOURNAL_SYMBOL, ""),
                placeholder="Search symbol",
                key="jv2_symbol",
                label_visibility="collapsed",
            )
            if symbol != st.session_state.get(JOURNAL_SYMBOL):
                st.session_state[JOURNAL_SYMBOL] = symbol
                st.session_state[JOURNAL_PAGE] = 0
                st.rerun()
        with col_status:
            status = st.selectbox(
                "Status",
                ["All", "Open", "Closed"],
                index=["All", "Open", "Closed"].index(st.session_state.get(JOURNAL_STATUS, "All")),
                key="jv2_status",
                label_visibility="collapsed",
            )
            if status != st.session_state.get(JOURNAL_STATUS):
                st.session_state[JOURNAL_STATUS] = status
                st.session_state[JOURNAL_PAGE] = 0
                st.rerun()
        with col_reset:
            if st.button("↺", key="jv2_reset", help="Reset filters"):
                start, end = _preset_to_range(PRESET_THIS_MONTH, today, week_start)
                _set_date_range(start, end, PRESET_THIS_MONTH)
                st.session_state[JOURNAL_SYMBOL] = ""
                st.session_state[JOURNAL_STATUS] = "All"
                st.session_state[JOURNAL_PAGE] = 0
                st.rerun()
    with col_upload:
        if st.button("📤", key="jv2_upload_btn", help="Upload trade history"):
            st.session_state[JOURNAL_V2_IMPORT_OPEN] = True
            st.rerun()

    date_from = st.session_state[JOURNAL_DATE_FROM]
    date_to = st.session_state[JOURNAL_DATE_TO]
    status_filter = None if st.session_state[JOURNAL_STATUS] == "All" else ("OPEN" if st.session_state[JOURNAL_STATUS] == "Open" else "CLOSED")
    symbol_contains = (st.session_state.get(JOURNAL_SYMBOL) or "").strip() or None

    repo = JournalRepository()

    # ----- Import panel (compact, when Upload history clicked) -----
    if st.session_state.get(JOURNAL_V2_IMPORT_OPEN):
        with st.expander("Import historic trades", expanded=True):
            _render_journal_v2_import_panel(repo)
            if st.button("Close", key="jv2_import_close"):
                st.session_state[JOURNAL_V2_IMPORT_OPEN] = False
                st.rerun()

    with st.expander("Analytics facts (P1B)", expanded=False):
        st.caption("Rebuild **fact_trades** and **daily_summary** from current journal (IST exit dates). Runs automatically after import/rebuild.")
        if st.button("Refresh fact_trades + daily_summary", key="jv2_p1b_refresh"):
            try:
                from risk_dashboard.journal.fact_trades import refresh_fact_trades
                from risk_dashboard.storage.daily_summary import refresh_all_daily_summary

                n = refresh_fact_trades()
                refresh_all_daily_summary()
                invalidate_journal_analytics_cache()
                st.success(f"fact_trades: {n} rows; daily_summary refreshed.")
                st.rerun()
            except Exception as ex:
                st.error(str(ex))

    tab_trades, tab_plans = st.tabs(["Trades", "Plans"])

    with tab_trades:
        # Use cache so expand/close reruns are instant (no refetch). Cache invalidated after sync/import.
        try:
            import time as _time
            _t0 = _time.perf_counter()
            enriched, summary = get_enriched_trades_and_summary(
                date_from=date_from,
                date_to=date_to,
                status=status_filter,
                symbol_contains=symbol_contains,
                strategy=None,
                invalidate_cache=False,
            )
            st.session_state.setdefault("v2_perf_report", {})["journal_get_enriched_s"] = round(
                _time.perf_counter() - _t0, 3
            )
        except Exception as e:
            st.error(f"Could not load trades: {e}")
            return

        # ----- Summary bar (6 cards) -----
        # Principle: larger tiles, font ceiling, dynamic font size by value length so full number fits (no truncation)
        def _summary_value_font_px(value_str: str, max_px: int = 34, min_px: int = 18) -> int:
            n = len(value_str)
            if n <= 4:
                return max_px
            if n <= 6:
                return 30
            if n <= 8:
                return 26
            if n <= 10:
                return 23
            if n <= 12:
                return 20
            return min_px

        st.markdown("<br>", unsafe_allow_html=True)
        st.markdown(f"<span style='font-size: {FONT_SECTION}px; font-weight: 600;'>Summary</span>", unsafe_allow_html=True)
        summary_card_height = 100
        summary_card_padding = 16
        card_base = (
            f"border-radius: 12px; padding: {summary_card_padding}px; border: 1px solid rgba(255,255,255,0.12); "
            f"background: rgba(255,255,255,0.04); height: {summary_card_height}px; box-sizing: border-box; "
            "display: flex; flex-direction: column; justify-content: flex-start; overflow: hidden;"
        )
        label_style = f"font-size: {FONT_CAPTION}px; opacity: 0.85; flex-shrink: 0; margin-bottom: 4px;"
        s1, s2, s3, s4, s5, s6 = st.columns(6)
        with s1:
            v = str(summary.trades_count)
            fs = _summary_value_font_px(v)
            val_style = f"font-size: {fs}px; font-weight: 800; line-height: 1.2; white-space: nowrap; min-width: 0;"
            st.markdown(
                f"<div style='{card_base}'><div style='{label_style}'>Trades</div>"
                f"<div style='{val_style}'>{v}</div></div>",
                unsafe_allow_html=True,
            )
        with s2:
            pnl_color = "#16a34a" if summary.total_pnl >= 0 else "#dc2626"
            pnl_str = format_inr_indian(summary.total_pnl)
            fs = _summary_value_font_px(pnl_str)
            val_style = f"font-size: {fs}px; font-weight: 800; line-height: 1.2; white-space: nowrap; min-width: 0; color: {pnl_color};"
            st.markdown(
                f"<div style='{card_base}'><div style='{label_style}'>Total PnL (₹)</div>"
                f"<div style='{val_style}'>{pnl_str}</div></div>",
                unsafe_allow_html=True,
            )
        with s3:
            r_color = "#16a34a" if summary.total_R >= 0 else "#dc2626"
            r_str = f"{summary.total_R:+.2f}R"
            fs = _summary_value_font_px(r_str)
            val_style = f"font-size: {fs}px; font-weight: 800; line-height: 1.2; white-space: nowrap; min-width: 0; color: {r_color};"
            st.markdown(
                f"<div style='{card_base}' title='Sum of R(c); 1R = capital × risk %% from Settings'>"
                f"<div style='{label_style}'>Total R(c)</div>"
                f"<div style='{val_style}'>{r_str}</div></div>",
                unsafe_allow_html=True,
            )
        with s4:
            win_pct = f"{summary.win_rate * 100:.1f}%" if summary.win_rate is not None else "—"
            fs = _summary_value_font_px(win_pct)
            val_style = f"font-size: {fs}px; font-weight: 800; line-height: 1.2; white-space: nowrap; min-width: 0;"
            st.markdown(
                f"<div style='{card_base}'><div style='{label_style}'>Win %</div>"
                f"<div style='{val_style}'>{win_pct}</div></div>",
                unsafe_allow_html=True,
            )
        with s5:
            exp_str = f"{summary.expectancy_R:+.2f}R" if summary.expectancy_R is not None else "—"
            fs = _summary_value_font_px(exp_str)
            val_style = f"font-size: {fs}px; font-weight: 800; line-height: 1.2; white-space: nowrap; min-width: 0;"
            st.markdown(
                f"<div style='{card_base}' title='R(c) basis: win_rate × avg_win − (1 − win_rate) × avg_loss'>"
                f"<div style='{label_style}'>Expectancy R(c)</div>"
                f"<div style='{val_style}'>{exp_str}</div></div>",
                unsafe_allow_html=True,
            )
        with s6:
            dd_str = f"{summary.max_drawdown_R:.2f}R"
            fs = _summary_value_font_px(dd_str)
            val_style = f"font-size: {fs}px; font-weight: 800; line-height: 1.2; white-space: nowrap; min-width: 0;"
            st.markdown(
                f"<div style='{card_base}' title='R(c): peak-to-trough on cumulative R(c) by exit time'>"
                f"<div style='{label_style}'>Max DD R(c)</div>"
                f"<div style='{val_style}'>{dd_str}</div></div>",
                unsafe_allow_html=True,
            )

        # ----- Trades: V1-style two tables (Open, Closed) with R + Indian formatting -----
        st.markdown("<br>", unsafe_allow_html=True)
        st.markdown(
            f"<span style='font-size: {FONT_SECTION}px; font-weight: 600;'>Trades</span>",
            unsafe_allow_html=True,
        )
        if not enriched:
            st.info("No trades in this range. Adjust dates or sync/import trades.")
            return

        open_enriched = [e for e in enriched if e.trade.status == "OPEN"]
        closed_enriched = [e for e in enriched if e.trade.status == "CLOSED"]

        _journal_trades_fragment(
            open_enriched=open_enriched,
            closed_enriched=closed_enriched,
            date_from=date_from,
            date_to=date_to,
            status_filter=status_filter or "",
            symbol_contains=symbol_contains or "",
        )

    with tab_plans:
        _render_plans_tab(repo)
