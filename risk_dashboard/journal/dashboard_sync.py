"""
Dashboard-level trade sync and reconciliation.
Run once when dashboard loads or when user clicks Refresh so that
daily realized PnL and trade data are up to date across all pages.

Pipeline (order matters):
  1. init_journal_db()
  2. [Optional] run_daily_instrument_sync(kite)  -- if due
  3. get_orders(kite) -> sync_executions_from_kite_orders(orders)
  4. rebuild_trades_from_executions()           -- execution-based builder; replaces trades table
  5. enrich_trades_with_expiry_metadata()      -- fill expiry_date from instrument master
  6. reconcile_expired_open_trades(kite, repo)  -- PERSISTENT EXPIRY CLOSE: close OPEN trades where
     expiry < today and broker has no position (expiry from instrument dump or symbol parse)
  7. run_reconciliation_check(kite, repo)
"""
from __future__ import annotations

import logging
import time
from typing import Any, Tuple

from risk_dashboard.broker.kite_client import get_orders
from risk_dashboard.journal.analytics_service_v2 import invalidate_journal_analytics_cache
from risk_dashboard.journal.db import init_journal_db
from risk_dashboard.journal.instrument_sync import (
    run_daily_instrument_sync,
    should_run_instrument_sync_today,
)
from risk_dashboard.journal.sync_service import sync_executions_from_kite_orders
from risk_dashboard.journal.trade_enrichment import enrich_trades_with_expiry_metadata
from risk_dashboard.journal.trade_service import rebuild_trades_from_executions
from risk_dashboard.journal.expiry_recon import reconcile_expired_open_trades
from risk_dashboard.journal.recon_detection import run_reconciliation_check
from risk_dashboard.journal.repository import JournalRepository

logger = logging.getLogger(__name__)


def run_dashboard_trade_sync(kite: Any) -> Tuple[int, int]:
    """
    Sync Kite orders, rebuild trades, enrich with expiry metadata, run expiry reconciliation.
    Instrument sync runs once per day.

    Returns (orders_considered, executions_inserted).
    """
    _t0 = time.perf_counter()
    _t_instr = 0.0
    init_journal_db()

    if should_run_instrument_sync_today():
        _ti = time.perf_counter()
        try:
            res = run_daily_instrument_sync(kite)
            if res.get("status") == "SUCCESS":
                logger.info("instrument_sync completed: %s", res)
            else:
                logger.warning("instrument_sync failed: %s", res.get("error"))
        except Exception as e:
            logger.warning("instrument_sync error: %s", e)
        _t_instr = time.perf_counter() - _ti

    _t_orders = time.perf_counter()
    orders = get_orders(kite)
    considered, inserted = sync_executions_from_kite_orders(orders)
    _t_after_sync_exec = time.perf_counter()
    rebuild_trades_from_executions()
    _t_after_rebuild = time.perf_counter()

    repo = JournalRepository()
    open_trades = repo.get_trades(status="OPEN", limit=500)
    enrich_trades_with_expiry_metadata(open_trades, repo)
    _t_after_enrich = time.perf_counter()

    # Step 6: persistent expiry close (after rebuild). Idempotent; closes OPEN expired trades.
    try:
        exp_result = reconcile_expired_open_trades(kite, repo)
        if exp_result.get("closed_count", 0) > 0:
            logger.info("expiry_recon: closed %s trades", exp_result["closed_count"])
    except Exception as e:
        logger.warning("expiry_recon error: %s", e)

    recon_summary = None
    try:
        recon_summary = run_reconciliation_check(kite, repo)
        if recon_summary.flags_open > 0:
            logger.info("recon_check: %s open flags, health=%s", recon_summary.flags_open, recon_summary.system_health)
    except Exception as e:
        logger.warning("recon_check error: %s", e)

    if recon_summary is not None:
        try:
            import streamlit as _st
            _st.session_state.v2_last_recon_at = time.time()
            _st.session_state.v2_last_recon_summary = {
                "flags_open": recon_summary.flags_open,
                "system_health": recon_summary.system_health,
            }
        except Exception:
            pass

    invalidate_journal_analytics_cache()
    _total = time.perf_counter() - _t0
    logger.info(
        "V2_PERF run_dashboard_trade_sync total=%.3fs | instrument_sync=%.3fs | get_orders+sync_exec=%.3fs | rebuild_trades=%.3fs | enrich_metadata=%.3fs | (expiry_recon+recon inline)",
        _total,
        _t_instr,
        _t_after_sync_exec - _t_orders,
        _t_after_rebuild - _t_after_sync_exec,
        _t_after_enrich - _t_after_rebuild,
    )
    try:
        import streamlit as _st

        r = _st.session_state.setdefault("v2_perf_report", {})
        r["trade_sync_total_s"] = round(_total, 3)
        r["trade_sync_instrument_s"] = round(_t_instr, 3)
        r["trade_sync_orders_sync_exec_s"] = round(_t_after_sync_exec - _t_orders, 3)
        r["trade_sync_rebuild_trades_s"] = round(_t_after_rebuild - _t_after_sync_exec, 3)
        r["trade_sync_enrich_metadata_s"] = round(_t_after_enrich - _t_after_rebuild, 3)
        r["trade_sync_skipped"] = False
    except Exception:
        pass
    return considered, inserted
