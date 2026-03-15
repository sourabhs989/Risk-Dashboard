"""
Trade service: group executions into logical trades (open/close by net quantity).
No exchange filter; idempotent via upsert by (exchange, tradingsymbol, product, entry_time).
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timezone
from typing import List, Optional, Tuple

from risk_dashboard.journal.models import ExecutionRow, TradeRow
from risk_dashboard.journal.repository import JournalRepository

logger = logging.getLogger(__name__)


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _instrument_key(ex: ExecutionRow) -> Tuple[str, str, str]:
    return (ex.exchange, ex.tradingsymbol, ex.product)


def _parse_ts(s: str) -> Optional[datetime]:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None


def group_executions_into_trades(executions: List[ExecutionRow]) -> List[Tuple[TradeRow, bool]]:
    """
    Group executions by instrument; for each instrument process in exchange_timestamp order.
    BUY adds to net_qty, SELL subtracts. When net goes 0 -> nonzero open trade; nonzero -> 0 close trade.
    No exchange filter. Returns (TradeRow, is_new) for upsert.
    """
    # Group by instrument, sort by time
    by_instrument: dict = defaultdict(list)
    for ex in executions:
        by_instrument[_instrument_key(ex)].append(ex)

    result: List[Tuple[TradeRow, bool]] = []
    for key, exs in by_instrument.items():
        exs_sorted = sorted(exs, key=lambda e: (e.exchange_timestamp, e.id or 0))
        trades = _run_net_qty_grouping(exs_sorted)
        for t, is_new in trades:
            result.append((t, is_new))
    return result


def _run_net_qty_grouping(exs: List[ExecutionRow]) -> List[Tuple[TradeRow, bool]]:
    """One instrument: exs sorted by exchange_timestamp. Returns (TradeRow, is_new) list."""
    net_qty = 0
    entry_sum_value = 0.0
    entry_qty = 0
    exit_sum_value = 0.0
    exit_qty = 0
    entry_time: Optional[str] = None
    direction: Optional[str] = None
    out: List[Tuple[TradeRow, bool]] = []

    for ex in exs:
        q = ex.quantity
        if ex.transaction_type == "BUY":
            sign = 1
        elif ex.transaction_type == "SELL":
            sign = -1
        else:
            continue

        prev_net = net_qty
        net_qty += sign * q

        if prev_net == 0 and net_qty != 0:
            # Open new trade
            entry_time = ex.exchange_timestamp
            direction = "LONG" if net_qty > 0 else "SHORT"
            entry_sum_value = q * ex.price
            entry_qty = abs(q)
            exit_sum_value = 0.0
            exit_qty = 0
        elif prev_net != 0 and net_qty == 0:
            # Close trade: include this fill in exit
            exit_sum_value += q * ex.price
            exit_qty += abs(q)
            avg_entry = entry_sum_value / entry_qty if entry_qty else 0.0
            avg_exit = exit_sum_value / exit_qty if exit_qty else 0.0
            total_entry = entry_qty
            total_exit = exit_qty
            if direction == "LONG":
                realized = (avg_exit - avg_entry) * total_exit
            else:
                realized = (avg_entry - avg_exit) * total_exit
            row = TradeRow(
                id=None,
                tradingsymbol=ex.tradingsymbol,
                exchange=ex.exchange,
                product=ex.product,
                direction=direction or "LONG",
                entry_time=entry_time or ex.exchange_timestamp,
                exit_time=ex.exchange_timestamp,
                status="CLOSED",
                net_quantity=0,
                total_entry_qty=total_entry,
                total_exit_qty=total_exit,
                avg_entry_price=avg_entry,
                avg_exit_price=avg_exit,
                realized_pnl=realized,
                created_at=_now_utc(),
                updated_at=_now_utc(),
            )
            out.append((row, True))
            entry_time = None
            direction = None
        elif prev_net != 0 and net_qty != 0:
            # Add to running entry or exit by direction
            if direction == "LONG":
                if ex.transaction_type == "BUY":
                    entry_sum_value += q * ex.price
                    entry_qty += q
                else:
                    exit_sum_value += q * ex.price
                    exit_qty += q
            else:  # SHORT
                if ex.transaction_type == "SELL":
                    entry_sum_value += q * ex.price
                    entry_qty += q
                else:
                    exit_sum_value += q * ex.price
                    exit_qty += q

    # Any open position left?
    if net_qty != 0 and entry_time and direction:
        total_entry = entry_qty
        total_exit = exit_qty
        avg_entry = entry_sum_value / entry_qty if entry_qty else 0.0
        avg_exit = exit_sum_value / total_exit if total_exit else 0.0
        row = TradeRow(
            id=None,
            tradingsymbol=exs[-1].tradingsymbol,
            exchange=exs[-1].exchange,
            product=exs[-1].product,
            direction=direction,
            entry_time=entry_time,
            exit_time=None,
            status="OPEN",
            net_quantity=net_qty,
            total_entry_qty=total_entry,
            total_exit_qty=total_exit,
            avg_entry_price=avg_entry,
            avg_exit_price=avg_exit,
            realized_pnl=None,
            created_at=_now_utc(),
            updated_at=_now_utc(),
        )
        out.append((row, True))

    return out


def run_grouping_for_recent_executions(
    repo: Optional[JournalRepository] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
) -> Tuple[int, int, int]:
    """
    Load executions (optionally filtered by date), group into trades, upsert. No exchange filter.
    Returns (executions_loaded, trades_upserted, open_count).
    """
    repo = repo or JournalRepository()
    # Load all executions (no limit) so historic import is fully grouped.
    executions = repo.get_executions(
        exchange=None,
        from_date=from_date,
        to_date=to_date,
        limit=None,
    )
    trades_with_new = group_executions_into_trades(executions)
    created_at = _now_utc()
    updated_at = _now_utc()
    upserted = 0
    open_count = 0
    for row, _ in trades_with_new:
        repo.upsert_trade(
            tradingsymbol=row.tradingsymbol,
            exchange=row.exchange,
            product=row.product,
            direction=row.direction,
            entry_time=row.entry_time,
            exit_time=row.exit_time,
            status=row.status,
            net_quantity=row.net_quantity,
            total_entry_qty=row.total_entry_qty,
            total_exit_qty=row.total_exit_qty,
            avg_entry_price=row.avg_entry_price,
            avg_exit_price=row.avg_exit_price,
            realized_pnl=row.realized_pnl,
            created_at=created_at,
            updated_at=updated_at,
        )
        upserted += 1
        if row.status == "OPEN":
            open_count += 1
    logger.info("grouping: executions_loaded=%s trades_upserted=%s open_count=%s", len(executions), upserted, open_count)
    return len(executions), upserted, open_count


def rebuild_trades_from_executions(
    repo: Optional[JournalRepository] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
) -> Tuple[int, int, List[str]]:
    """
    Derive trades from executions (order → trade lifecycle). Replaces all trades with
    deterministic build from COMPLETE orders. No exchange filter.
    Applies cross-source overlap filter so kite rows overlapping csv_import are excluded.
    Returns (executions_used, trades_written, validation_errors).
    """
    from risk_dashboard.journal.execution_overlap_filter import filter_overlapping_kite_executions
    from risk_dashboard.journal.order_trade_builder import build_trades_from_orders
    from risk_dashboard.storage.deleted_positions import (
        build_position_key_from_built_trade,
        get_deleted_position_keys,
        is_position_key_deleted,
    )

    repo = repo or JournalRepository()
    order_like = repo.get_executions_as_order_like_list(from_date=from_date, to_date=to_date)
    order_like, overlap_diagnostics = filter_overlapping_kite_executions(order_like)
    if overlap_diagnostics.get("total_excluded", 0) > 0:
        logger.info(
            "rebuild_trades: overlap_filter excluded %s kite rows by_symbol=%s",
            overlap_diagnostics["total_excluded"],
            overlap_diagnostics.get("by_symbol", {}),
        )
    built_trades, errors = build_trades_from_orders(order_like)
    for err in errors:
        logger.warning("trade_builder: %s", err)
    # Do not re-insert trades that the user has deleted (product-agnostic match)
    deleted_keys = get_deleted_position_keys()
    if deleted_keys:
        built_trades = [
            t for t in built_trades
            if not is_position_key_deleted(build_position_key_from_built_trade(t), deleted_keys)
        ]
    count = repo.replace_trades_from_built(built_trades)
    open_count = sum(1 for t in built_trades if t.status == "OPEN")
    logger.info("rebuild_trades: executions_used=%s trades_written=%s open_count=%s errors=%s", len(order_like), count, open_count, len(errors))
    try:
        from risk_dashboard.journal.fact_trades import refresh_fact_trades
        from risk_dashboard.storage.daily_summary import refresh_all_daily_summary

        refresh_fact_trades()
        # Full daily_summary rebuild — same trade set as Journal (deleted excluded in by_d).
        # Narrow range-only refresh left other calendar days stale vs journal.
        refresh_all_daily_summary()
    except Exception as ex:
        logger.warning("P1B refresh after rebuild: %s", ex)
    return len(order_like), count, errors
