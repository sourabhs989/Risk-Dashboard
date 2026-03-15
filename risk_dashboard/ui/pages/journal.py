"""
Journal page: trades view and plans. UI only; data from repository.
Clean trader-focused layout: two tabs (Trades, Plans), small Sync/Import actions.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import io
import streamlit as st
import uuid
from datetime import datetime, timedelta

from risk_dashboard.journal.db import init_journal_db
from risk_dashboard.journal.repository import JournalRepository
from risk_dashboard.journal.sync_service import sync_executions_from_kite_orders
from risk_dashboard.journal.trade_service import rebuild_trades_from_executions, run_grouping_for_recent_executions
from risk_dashboard.journal.plan_service import (
    create_plan,
    get_plans_for_month,
    get_plan_by_id,
    update_plan as update_plan_service,
    save_screenshot_for_plan,
    resolve_screenshot_full_path,
    delete_plan,
    compute_planned_metrics,
)
from risk_dashboard.journal.settings import AUTOSYNC_INTERVAL_SECONDS
from risk_dashboard.journal.csv_import import import_executions_from_csv
from risk_dashboard.journal.screenshot_interpreter import (
    interpret_plan_from_image_bytes,
    DraftPlanResult,
)
from risk_dashboard.kite_auth import ensure_kite
from risk_dashboard.broker.kite_client import get_orders


def _ensure_db():
    init_journal_db()


def _run_autosync(kite):
    """Sync recent Kite orders into executions, then rebuild trades from orders (order→trade lifecycle). Idempotent."""
    orders = get_orders(kite)
    considered, inserted = sync_executions_from_kite_orders(orders)
    rebuild_trades_from_executions()
    return considered, inserted


def _default_start_date():
    """First day of current month."""
    n = datetime.now()
    return n.replace(day=1).date()


def _default_end_date():
    """Today."""
    return datetime.now().date()


def render_journal_page():
    try:
        _ensure_db()
    except Exception as e:
        st.error("Could not initialize journal database")
        st.exception(e)
        return
    repo = JournalRepository()

    try:
        from streamlit_autorefresh import st_autorefresh
        st_autorefresh(interval=5 * 60 * 1000, key="journal_autorefresh")
    except Exception:
        pass

    # Kite auth
    try:
        kite = ensure_kite()
    except RuntimeError as e:
        st.error("🔐 **Authentication Required**")
        st.info(str(e))
        st.stop()

    # Session state for sync and import panel
    if "journal_last_sync" not in st.session_state:
        st.session_state.journal_last_sync = 0
    if "journal_sync_counts" not in st.session_state:
        st.session_state.journal_sync_counts = (0, 0)
    if "journal_import_open" not in st.session_state:
        st.session_state.journal_import_open = False

    now = time.time()
    if now - st.session_state.journal_last_sync >= AUTOSYNC_INTERVAL_SECONDS:
        considered, inserted = _run_autosync(kite)
        st.session_state.journal_last_sync = now
        st.session_state.journal_sync_counts = (considered, inserted)

    # Header: title left; toolbar (Sync, Import) right; "Last synced" muted under title
    col_title, col_actions = st.columns([4, 1])
    with col_title:
        st.title("Journal")
        last_sync_ts = st.session_state.journal_last_sync
        if last_sync_ts and last_sync_ts > 0:
            try:
                last_sync_str = datetime.fromtimestamp(last_sync_ts).strftime("%b %d, %H:%M")
            except Exception:
                last_sync_str = "—"
            st.caption(f"Last synced: {last_sync_str}")
        else:
            st.caption("Last synced: —")
    with col_actions:
        sync_col, import_col = st.columns(2)
        with sync_col:
            sync_clicked = st.button("↻", key="journal_sync_btn", help="Sync latest trades")
        with import_col:
            import_clicked = st.button("↑", key="journal_import_btn", help="Import historic trades")
        if sync_clicked:
            with st.spinner("Syncing…"):
                considered, inserted = _run_autosync(kite)
                st.session_state.journal_last_sync = time.time()
                st.session_state.journal_sync_counts = (considered, inserted)
            st.toast(f"Synced: {inserted} new executions")
            st.rerun()
        if import_clicked:
            st.session_state.journal_import_open = True
            st.rerun()

    # Import panel (expander, only when opened via Import button)
    if st.session_state.get("journal_import_open"):
        with st.expander("Import historic trades", expanded=True):
            _render_import_panel(repo)
            if st.button("Close", key="journal_import_close"):
                st.session_state.journal_import_open = False
                st.rerun()

    # Two tabs only: Trades, Plans
    tab_trades, tab_plans = st.tabs(["Trades", "Plans"])

    with tab_trades:
        _render_trades_tab(repo)

    with tab_plans:
        _render_plans_tab(repo)


def _render_trades_tab(repo: JournalRepository):
    """Trades tab: date range, symbol search; two flat tables (Open, Closed) with Date column."""
    # Compact filter strip
    c1, c2, c3 = st.columns([2, 2, 2])
    with c1:
        start_date = st.date_input("From", value=_default_start_date(), key="journal_start_date")
    with c2:
        end_date = st.date_input("To", value=_default_end_date(), key="journal_end_date")
    with c3:
        symbol_search = st.text_input(
            "Symbol",
            placeholder="Search symbol…",
            key="journal_symbol_search",
        )

    from_date = start_date.isoformat() if start_date else _default_start_date().isoformat()
    to_date = end_date.isoformat() if end_date else _default_end_date().isoformat()
    symbol_filter = (symbol_search.strip() or None)

    # Two flat fetches: open and closed (repository returns display dicts with Date column)
    open_rows = repo.get_trades_for_display(
        from_date=from_date, to_date=to_date, status="OPEN", symbol_filter=symbol_filter
    )
    closed_rows = repo.get_trades_for_display(
        from_date=from_date, to_date=to_date, status="CLOSED", symbol_filter=symbol_filter
    )

    total_trades = len(open_rows) + len(closed_rows)
    total_pnl = 0.0
    for r in closed_rows:
        p = r.get("PnL")
        if p != "" and p is not None:
            try:
                total_pnl += float(p)
            except (TypeError, ValueError):
                pass

    # Summary strip (subtle)
    if total_trades > 0:
        st.markdown("")
        s1, s2, s3, s4 = st.columns(4)
        s1.metric("Trades", total_trades)
        s2.metric("Open", len(open_rows))
        s3.metric("Closed", len(closed_rows))
        s4.metric("PnL (range)", f"₹{total_pnl:,.2f}", delta=f"₹{total_pnl:+,.2f}" if total_pnl != 0 else None)
        st.markdown("---")

    if total_trades == 0:
        st.info("No trades in this range. Adjust dates or import a historic file.")
        return

    # Open trades — one table
    st.markdown("**Open trades**")
    st.markdown("")
    if not open_rows:
        st.caption("No open trades in this range.")
    else:
        st.dataframe(open_rows, width="stretch", hide_index=True)
    st.markdown("")
    st.markdown("---")
    st.markdown("")

    # Closed trades — summary PnL (dynamic with date filter) + table
    st.markdown("**Closed trades**")
    # Summary PnL for the selected date range; dates in small font
    st.markdown(f"**Profit/Loss:** ₹{total_pnl:,.2f}")
    st.caption(f"{from_date[:10]} to {to_date[:10]}")
    st.markdown("")
    if not closed_rows:
        st.caption("No closed trades in this range.")
    else:
        st.dataframe(closed_rows, width="stretch", hide_index=True)


def _render_import_panel(repo: JournalRepository):
    """Import UI inside expander: upload + import; result summary (X imported, Y skipped, Z trades)."""
    st.caption(
        "Download your trade book (CSV or XLSX) from Zerodha Console → Reports → Tradebook, then upload below."
    )
    if "journal_last_import" in st.session_state:
        last = st.session_state["journal_last_import"]
        inserted = last.get("inserted", 0)
        skipped = last.get("debug", {}).get("skipped_duplicate", 0)
        trades_upserted = last.get("trades_upserted", 0)
        st.caption(
            f"**Result:** {inserted} executions imported, {skipped} skipped (duplicates), {trades_upserted} trades built."
        )
        if st.button("Clear result", key="journal_clear_last_import"):
            del st.session_state["journal_last_import"]
            st.rerun()

    file = st.file_uploader(
        "Choose CSV or Excel",
        type=["csv", "xlsx"],
        key="journal_csv_upload",
        label_visibility="collapsed",
    )
    if file is None:
        return

    raw = file.read()
    if file.name and file.name.lower().endswith(".xlsx"):
        try:
            from risk_dashboard.journal.csv_import import xlsx_to_csv_string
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

    if st.button("Import and build trades", type="primary", key="journal_csv_import_btn"):
        progress_bar = st.progress(0.0, text="Importing…")
        status = st.empty()

        def on_progress(current: int, total: int, inserted: int):
            if total:
                progress_bar.progress(min(1.0, current / total), text=f"Row {current}/{total} — {inserted} inserted")
            status.caption(f"Row {current}/{total} — **{inserted}** inserted.")

        parsed, inserted, errors, debug = import_executions_from_csv(
            content, repo=repo, progress_callback=on_progress, file_name=file.name
        )
        progress_bar.progress(1.0, text="Building trades…")
        status.caption("Grouping into trades…")
        _, trades_upserted, _ = rebuild_trades_from_executions(repo=repo)

        st.session_state["journal_last_import"] = {
            "parsed": parsed,
            "inserted": inserted,
            "trades_upserted": trades_upserted,
            "errors": errors,
            "debug": debug,
        }
        st.toast(f"Done: {inserted} executions, {trades_upserted} trades")
        st.rerun()


def _month_options():
    out = []
    now = datetime.now()
    for i in range(24):
        d = now - timedelta(days=30 * i)
        out.append(d.strftime("%Y-%m"))
    return out


def _format_inr(value):
    """Format number as Indian Rupees (lakhs/crores comma style)."""
    if value is None:
        return "—"
    try:
        n = float(value)
        if n == 0:
            return "₹0"
        s = f"{abs(n):,.2f}"
        if n < 0:
            s = "-" + s
        return "₹" + s
    except (TypeError, ValueError):
        return "—"


def _default_draft():
    return {
        "id": str(uuid.uuid4()),
        "planned_date": datetime.now().strftime("%Y-%m-%d"),
        "tradingsymbol": "",
        "direction": "LONG",
        "strategy_label": "",
        "planned_lots": 1,
        "qty_per_lot": 1,
        "planned_entry": 0.0,
        "planned_sl": 0.0,
        "planned_target": 0.0,
        "notes": "",
    }


def _render_plans_tab(repo: JournalRepository):
    """Plans tab: Planned trades table at top (View opens detail with Back); Add plan button; Draft section below."""
    if "journal_plans_month" not in st.session_state:
        st.session_state.journal_plans_month = datetime.now().strftime("%Y-%m")
    if "journal_selected_plan_id" not in st.session_state:
        st.session_state.journal_selected_plan_id = None
    if "journal_show_add_plan" not in st.session_state:
        st.session_state.journal_show_add_plan = False
    if "journal_draft_plans" not in st.session_state:
        st.session_state.journal_draft_plans = []

    plan_month = st.selectbox("Month", options=_month_options(), index=0, key="journal_plans_month")
    plans = get_plans_for_month(plan_month or datetime.now().strftime("%Y-%m"))

    # --- 1) If a plan is selected, show detail/edit view with Back button ---
    selected_id = st.session_state.journal_selected_plan_id
    if selected_id is not None:
        plan = get_plan_by_id(selected_id)
        if plan is None:
            st.session_state.journal_selected_plan_id = None
            st.rerun()
        else:
            if st.button("← Back to list", key="journal_back_to_plans"):
                st.session_state.journal_selected_plan_id = None
                st.rerun()
            st.markdown("### Plan details")
            _render_plan_edit_form(repo, plan)
            return

    # --- 2) Planned trades table at TOP (each row has View button) ---
    st.markdown("### Planned trades")
    if not plans:
        st.caption("No plans for this month.")
    else:
        # Table header
        header_cols = st.columns([2, 2, 1, 2, 1, 1, 1, 1])
        headers = ["Date", "Symbol", "Dir", "Strategy", "Lots", "Risk (₹)", "RR", "Action"]
        for c, h in zip(header_cols, headers):
            c.markdown(f"**{h}**")
        for p in plans:
            risk_str = _format_inr(p.planned_risk_rupees or p.max_risk_rupees)
            rr_str = f"{p.planned_rr:.2f}" if p.planned_rr is not None else "—"
            label = (p.strategy_label or p.strategy or "—")[:12]
            row_cols = st.columns([2, 2, 1, 2, 1, 1, 1, 1])
            row_cols[0].write(p.planned_date)
            row_cols[1].write(p.tradingsymbol)
            row_cols[2].write(p.direction)
            row_cols[3].write(label)
            row_cols[4].write(p.planned_lots)
            row_cols[5].write(risk_str)
            row_cols[6].write(rr_str)
            with row_cols[7]:
                if st.button("View", key=f"view_plan_{p.id}"):
                    st.session_state.journal_selected_plan_id = p.id
                    st.rerun()
        st.markdown("---")

    # --- 3) Add plan button; show draft section only when clicked ---
    if st.button("➕ Add plan", key="journal_add_plan_btn"):
        st.session_state.journal_show_add_plan = True
        st.session_state.journal_draft_plans = st.session_state.journal_draft_plans + [_default_draft()]
        st.rerun()

    if st.session_state.journal_show_add_plan:
        st.markdown("### Draft plans")
        # Screenshot upload (optional): interpret and create a new draft
        st.caption("Upload a chart screenshot to auto-fill a draft (TradingView-style).")
        screenshot_upload = st.file_uploader(
            "Upload screenshot (optional)",
            type=["png", "jpg", "jpeg", "gif", "webp"],
            key="journal_screenshot_interpret_upload",
        )
        if screenshot_upload is not None:
            raw = screenshot_upload.read()
            if raw:
                file_key = (screenshot_upload.name, len(raw))
                if "journal_last_interpreted_key" not in st.session_state:
                    st.session_state.journal_last_interpreted_key = None
                if st.session_state.journal_last_interpreted_key != file_key:
                    st.session_state.journal_last_interpreted_key = file_key
                    progress_bar = st.progress(0.0, text="Starting…")
                    status_placeholder = st.empty()
                    def on_progress(p: float, msg: str):
                        progress_bar.progress(min(1.0, p), text=msg)
                        status_placeholder.caption(msg)
                    try:
                        result = interpret_plan_from_image_bytes(
                            raw,
                            suffix=Path(screenshot_upload.name).suffix or ".png",
                            progress_callback=on_progress,
                        )
                    except Exception as e:
                        progress_bar.progress(1.0, text="Error")
                        status_placeholder.caption("")
                        st.error(f"Interpretation failed: {e}")
                        result = None
                    progress_bar.progress(1.0, text="Done")
                    status_placeholder.caption("")
                    if result is not None:
                        planned_date = datetime.now().strftime("%Y-%m-%d")
                        draft = result.to_draft_dict(planned_date)
                        draft["id"] = str(uuid.uuid4())
                        draft["_screenshot_bytes"] = raw
                        draft["_screenshot_filename"] = screenshot_upload.name or "screenshot.png"
                        draft["_interpretation_result"] = result
                        st.session_state.journal_draft_plans = st.session_state.journal_draft_plans + [draft]
                        has_data = bool(
                            (result.symbol or result.entry is not None or result.sl is not None or result.target is not None)
                        )
                        if has_data:
                            st.success("Draft created from screenshot. Review and edit below, then Save as plan.")
                        else:
                            st.info("Could not extract plan data from this screenshot; draft created with blanks. Fill in the fields below or try another image.")
                        st.rerun()
                    else:
                        st.info("Could not extract plan data from this screenshot (e.g. no text detected). Add a draft manually below or try another image.")
        drafts = st.session_state.journal_draft_plans
        if not drafts:
            st.caption("No drafts. Click « Add plan » to create one, or upload a screenshot above.")
        else:
            for idx, draft in enumerate(drafts):
                title = draft.get("tradingsymbol") or f"Draft {idx + 1}"
                with st.expander(f"📝 {title}", expanded=(len(drafts) == 1)):
                    _render_draft_form(repo, draft, idx)
        st.markdown("")
        if st.button("New draft", key="journal_new_draft_btn"):
            st.session_state.journal_draft_plans = st.session_state.journal_draft_plans + [_default_draft()]
            st.rerun()


def _render_plan_edit_form(repo: JournalRepository, plan) -> None:
    """Editable form for an existing plan: Update plan + Delete. Back is shown above by caller."""
    with st.form(f"journal_edit_plan_{plan.id}"):
        col_left, col_right = st.columns(2)
        with col_left:
            st.caption("Trade identity & sizing")
            planned_date = st.text_input("Planned date", value=plan.planned_date, key=f"edit_date_{plan.id}")
            tradingsymbol = st.text_input("Tradingsymbol", value=plan.tradingsymbol, key=f"edit_symbol_{plan.id}")
            direction = st.selectbox("Direction", ["LONG", "SHORT"], index=0 if plan.direction == "LONG" else 1, key=f"edit_dir_{plan.id}")
            strategy_label = st.text_input("Strategy label", value=(plan.strategy_label or plan.strategy or ""), key=f"edit_strategy_{plan.id}")
            planned_lots = st.number_input("Planned lots", value=plan.planned_lots, min_value=1, step=1, key=f"edit_lots_{plan.id}")
            qty_per_lot = st.number_input("Qty per lot", value=plan.qty_per_lot, min_value=1, step=1, key=f"edit_qty_{plan.id}")
        with col_right:
            st.caption("Prices & outcomes")
            planned_entry = st.number_input("Planned entry", value=float(plan.planned_entry), format="%.2f", key=f"edit_entry_{plan.id}")
            planned_sl = st.number_input("Planned SL", value=float(plan.planned_sl), format="%.2f", key=f"edit_sl_{plan.id}")
            planned_target = st.number_input("Planned target", value=float(plan.planned_target), format="%.2f", key=f"edit_target_{plan.id}")
            comp_risk, comp_reward, comp_rr, _ = compute_planned_metrics(
                planned_entry, planned_sl, planned_target, planned_lots, qty_per_lot
            )
            st.caption("Computed")
            st.text(f"Risk: {_format_inr(comp_risk)}  Reward: {_format_inr(comp_reward)}  R:R — {comp_rr or '—'}")
            if plan.screenshot_path:
                full = resolve_screenshot_full_path(plan.screenshot_path)
                if full and full.exists():
                    st.image(str(full), width="stretch")
                    st.caption("Screenshot attached")
            screenshot_file = st.file_uploader("Replace screenshot", type=["png", "jpg", "jpeg", "gif", "webp"], key=f"edit_ss_{plan.id}")
        notes = st.text_area("Notes", value=plan.notes or "", key=f"edit_notes_{plan.id}", label_visibility="collapsed")
        st.caption("Notes")
        col_submit, col_del, _ = st.columns([1, 1, 2])
        with col_submit:
            submitted = st.form_submit_button("Update plan")
        with col_del:
            delete_clicked = st.form_submit_button("Delete plan")
        if submitted:
            update_plan_service(
                plan.id,
                planned_date=planned_date,
                tradingsymbol=tradingsymbol,
                direction=direction,
                planned_entry=planned_entry,
                planned_sl=planned_sl,
                planned_target=planned_target,
                planned_lots=int(planned_lots),
                qty_per_lot=int(qty_per_lot),
                strategy_label=strategy_label or None,
                notes=notes or None,
            )
            if screenshot_file:
                try:
                    save_screenshot_for_plan(plan.id, screenshot_file, filename=screenshot_file.name)
                except Exception as e:
                    st.warning(f"Screenshot save failed: {e}")
            st.toast("Plan updated")
            st.session_state.journal_selected_plan_id = None
            st.rerun()
        if delete_clicked:
            delete_plan(plan.id)
            st.toast("Plan deleted")
            st.session_state.journal_selected_plan_id = None
            st.rerun()


def _render_draft_form(repo: JournalRepository, draft: dict, idx: int) -> None:
    """Form for one draft: Save draft (local) and Save as plan (persist). Shows interpretation confidence if from screenshot."""
    did = draft.get("id", str(uuid.uuid4()))
    interp = draft.get("_interpretation_result")
    if interp is not None and isinstance(interp, DraftPlanResult):
        if draft.get("_screenshot_bytes"):
            st.image(draft["_screenshot_bytes"], caption="Screenshot")
        st.caption("**Extraction confidence:** " + interp.overall_confidence)
        for fname, conf in (interp.field_confidence or {}).items():
            st.caption(f"  {fname}: {conf}")
        if interp.stop_distance is not None or interp.target_distance is not None:
            st.caption(f"Stop distance detected: {interp.stop_distance}  Target distance: {interp.target_distance}")
        if interp.rr_from_overlay is not None or interp.rr_computed is not None:
            st.caption(f"RR from overlay: {interp.rr_from_overlay}  RR computed: {interp.rr_computed}")
        if interp.overall_confidence == "LOW":
            st.warning("Low confidence — please confirm or edit the fields below before saving.")
    strategy_label = st.text_input("Strategy label", value=draft.get("strategy_label", ""), key=f"draft_strat_{did}", placeholder="e.g. Breakout")
    suggestions = repo.get_strategy_label_suggestions(strategy_label) if strategy_label else []
    if suggestions:
        st.caption("Suggestions:")
        for i, s in enumerate(suggestions[:5]):
            if st.button(s, key=f"draft_sugg_{did}_{i}"):
                st.session_state[f"draft_strat_{did}"] = s
                st.rerun()
    with st.form(f"journal_draft_form_{did}"):
        col_left, col_right = st.columns(2)
        with col_left:
            planned_date = st.text_input("Planned date", value=draft.get("planned_date", ""), key=f"draft_date_{did}")
            tradingsymbol = st.text_input("Tradingsymbol", value=draft.get("tradingsymbol", ""), key=f"draft_symbol_{did}")
            direction = st.selectbox("Direction", ["LONG", "SHORT"], index=0 if draft.get("direction") == "LONG" else 1, key=f"draft_dir_{did}")
            planned_lots = st.number_input("Planned lots", value=int(draft.get("planned_lots", 1)), min_value=1, step=1, key=f"draft_lots_{did}")
            qty_per_lot = st.number_input("Qty per lot", value=int(draft.get("qty_per_lot", 1)), min_value=1, step=1, key=f"draft_qty_{did}")
        with col_right:
            planned_entry = st.number_input("Planned entry", value=float(draft.get("planned_entry", 0)), format="%.2f", key=f"draft_entry_{did}")
            planned_sl = st.number_input("Planned SL", value=float(draft.get("planned_sl", 0)), format="%.2f", key=f"draft_sl_{did}")
            planned_target = st.number_input("Planned target", value=float(draft.get("planned_target", 0)), format="%.2f", key=f"draft_target_{did}")
            screenshot_file = st.file_uploader("Screenshot", type=["png", "jpg", "jpeg", "gif", "webp"], key=f"draft_ss_{did}")
            comp_risk, comp_reward, comp_rr, _ = compute_planned_metrics(
                planned_entry, planned_sl, planned_target, planned_lots, qty_per_lot
            )
            st.caption("Computed")
            st.text(f"Risk: {_format_inr(comp_risk)}  R:R — {comp_rr or '—'}")
        notes = st.text_area("Notes", value=draft.get("notes", ""), key=f"draft_notes_{did}", label_visibility="collapsed")
        st.caption("Notes")
        save_draft = st.form_submit_button("Save draft")
        save_as_plan = st.form_submit_button("Save as plan")
        discard = st.form_submit_button("Discard draft")
        if save_draft:
            new_draft = {
                "id": did,
                "planned_date": planned_date,
                "tradingsymbol": tradingsymbol,
                "direction": direction,
                "strategy_label": st.session_state.get(f"draft_strat_{did}", strategy_label) or "",
                "planned_lots": planned_lots,
                "qty_per_lot": qty_per_lot,
                "planned_entry": planned_entry,
                "planned_sl": planned_sl,
                "planned_target": planned_target,
                "notes": notes,
            }
            if draft.get("_interpretation_result") is not None:
                new_draft["_interpretation_result"] = draft["_interpretation_result"]
            if draft.get("_screenshot_bytes") is not None:
                new_draft["_screenshot_bytes"] = draft["_screenshot_bytes"]
                new_draft["_screenshot_filename"] = draft.get("_screenshot_filename", "screenshot.png")
            drafts = st.session_state.journal_draft_plans
            st.session_state.journal_draft_plans = [d if d.get("id") != did else new_draft for d in drafts]
            st.toast("Draft saved locally")
            st.rerun()
        if save_as_plan and planned_date and tradingsymbol:
            strat_val = st.session_state.get(f"draft_strat_{did}", strategy_label) or ""
            plan_id, rr, planned_risk, max_reward = create_plan(
                planned_date=planned_date,
                tradingsymbol=tradingsymbol,
                direction=direction,
                planned_entry=planned_entry,
                planned_sl=planned_sl,
                planned_target=planned_target,
                planned_lots=int(planned_lots),
                qty_per_lot=int(qty_per_lot),
                strategy_label=strat_val,
                notes=notes or "",
            )
            # Use uploaded file from form, or stored screenshot bytes from interpreter
            if screenshot_file:
                try:
                    save_screenshot_for_plan(plan_id, screenshot_file, filename=screenshot_file.name)
                except Exception as e:
                    st.warning(f"Screenshot save failed: {e}")
            elif draft.get("_screenshot_bytes"):
                try:
                    save_screenshot_for_plan(
                        plan_id,
                        io.BytesIO(draft["_screenshot_bytes"]),
                        filename=draft.get("_screenshot_filename", "screenshot.png"),
                    )
                except Exception as e:
                    st.warning(f"Screenshot save failed: {e}")
            st.session_state.journal_draft_plans = [d for d in st.session_state.journal_draft_plans if d.get("id") != did]
            st.toast(f"Plan saved. Risk {_format_inr(planned_risk)}, R:R {rr}")
            if not st.session_state.journal_draft_plans:
                st.session_state.journal_show_add_plan = False
            st.rerun()
        if discard:
            st.session_state.journal_draft_plans = [d for d in st.session_state.journal_draft_plans if d.get("id") != did]
            if not st.session_state.journal_draft_plans:
                st.session_state.journal_show_add_plan = False
            st.toast("Draft discarded")
            st.rerun()
