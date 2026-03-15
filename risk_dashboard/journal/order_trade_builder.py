"""
Trade reconciliation: derive trades from orders (order → trade lifecycle).

Orders are events; trades are derived state. Deterministic net-qty matching per tradingsymbol
with support for scale-in, scale-out, partial exits, and flips (long→short, short→long).
"""
from __future__ import annotations

import hashlib
import json
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

COMPLETE_STATUS = "COMPLETE"
FILLED_STATUS = "FILLED"


@dataclass
class BuiltTrade:
    """One derived trade (round-trip or open position)."""
    trade_id: str
    tradingsymbol: str
    exchange: str
    product: str
    direction: str  # LONG | SHORT
    status: str  # OPEN | CLOSED
    open_time: str
    close_time: Optional[str]
    qty_opened: int
    qty_closed: int
    avg_entry_price: float
    avg_exit_price: float
    realized_pnl: Optional[float]
    entry_order_ids: List[str]
    exit_order_ids: List[str]
    net_quantity: int = 0  # remaining open qty (0 if CLOSED)


def _order_key(ord: Dict[str, Any]) -> str:
    """Sort key: exchange_timestamp ascending."""
    return ord.get("exchange_timestamp") or ord.get("order_timestamp") or ""


def _ts(ord: Dict[str, Any]) -> str:
    ts = ord.get("exchange_timestamp") or ord.get("order_timestamp")
    if hasattr(ts, "isoformat"):
        return ts.isoformat()
    return str(ts) if ts else ""


def preprocess_orders(orders: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Filter to COMPLETE, filled_quantity > 0; sort by exchange_timestamp ascending.
    Normalizes quantity and price from order or execution row.
    """
    out = []
    for o in orders:
        if not isinstance(o, dict):
            continue
        status = (o.get("status") or "").strip().upper()
        if status not in (COMPLETE_STATUS, FILLED_STATUS):
            continue
        q = o.get("filled_quantity") or o.get("quantity") or 0
        try:
            q = int(q)
        except (TypeError, ValueError):
            q = 0
        if q <= 0:
            continue
        p = o.get("average_price") or o.get("price") or 0
        try:
            p = float(p)
        except (TypeError, ValueError):
            p = 0.0
        ts = _ts(o)
        if not ts:
            continue
        symbol = (o.get("tradingsymbol") or "").strip()
        if not symbol:
            continue
        txn = (o.get("transaction_type") or "").strip().upper()
        if txn not in ("BUY", "SELL"):
            continue
        order_id = str(o.get("order_id", ""))
        out.append({
            "order_id": order_id,
            "tradingsymbol": symbol,
            "exchange_timestamp": ts,
            "transaction_type": txn,
            "filled_quantity": q,
            "average_price": p,
            "exchange": (o.get("exchange") or "").strip() or "NFO",
            "product": (o.get("product") or "NRML").strip(),
        })
    out.sort(key=_order_key)
    return out


def _make_trade_id(tradingsymbol: str, open_time: str, direction: str) -> str:
    """Deterministic trade_id from symbol + open_time + direction."""
    raw = f"{tradingsymbol}|{open_time}|{direction}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def build_trades_from_orders(orders: List[Dict[str, Any]]) -> Tuple[List[BuiltTrade], List[str]]:
    """
    Derive trades from orders. Groups by tradingsymbol, processes in timestamp order.
    Returns (list of BuiltTrade, list of validation error messages).
    """
    eligible = preprocess_orders(orders)
    by_symbol: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for o in eligible:
        by_symbol[o["tradingsymbol"]].append(o)

    trades_out: List[BuiltTrade] = []
    errors: List[str] = []

    for symbol, symbol_orders in by_symbol.items():
        symbol_orders.sort(key=_order_key)
        symbol_trades, symbol_errors = _build_trades_for_symbol(symbol, symbol_orders)
        trades_out.extend(symbol_trades)
        errors.extend(symbol_errors)

    # Validation
    val_errors = _validate_trades(trades_out, eligible)
    errors.extend(val_errors)

    return trades_out, errors


def _build_trades_for_symbol(
    symbol: str,
    symbol_orders: List[Dict[str, Any]],
) -> Tuple[List[BuiltTrade], List[str]]:
    """Process orders for one tradingsymbol; return trades and any errors."""
    trades_out: List[BuiltTrade] = []
    errors: List[str] = []

    net_qty = 0
    open_trade: Optional[Dict[str, Any]] = None  # current open trade state

    for o in symbol_orders:
        side = o["transaction_type"]
        q = o["filled_quantity"]
        p = o["average_price"]
        order_id = o["order_id"]
        ts = o["exchange_timestamp"]
        exchange = o["exchange"]
        product = o["product"]

        if net_qty == 0:
            if side == "BUY":
                open_trade = {
                    "tradingsymbol": symbol,
                    "exchange": exchange,
                    "product": product,
                    "direction": "LONG",
                    "open_time": ts,
                    "entry_value_sum": q * p,
                    "entry_qty_sum": q,
                    "exit_value_sum": 0.0,
                    "exit_qty_sum": 0,
                    "entry_order_ids": [order_id],
                    "exit_order_ids": [],
                }
                net_qty = q
            else:
                open_trade = {
                    "tradingsymbol": symbol,
                    "exchange": exchange,
                    "product": product,
                    "direction": "SHORT",
                    "open_time": ts,
                    "entry_value_sum": q * p,
                    "entry_qty_sum": q,
                    "exit_value_sum": 0.0,
                    "exit_qty_sum": 0,
                    "entry_order_ids": [order_id],
                    "exit_order_ids": [],
                }
                net_qty = -q

        elif net_qty > 0:
            # Existing LONG
            if side == "BUY":
                open_trade["entry_value_sum"] += q * p
                open_trade["entry_qty_sum"] += q
                open_trade["entry_order_ids"].append(order_id)
                net_qty += q
            else:
                close_qty = min(q, net_qty)
                open_trade["exit_value_sum"] += close_qty * p
                open_trade["exit_qty_sum"] += close_qty
                open_trade["exit_order_ids"].append(order_id)
                net_qty -= close_qty
                if net_qty == 0:
                    bt = _finalize_trade(open_trade, ts)
                    trades_out.append(bt)
                    open_trade = None
                else:
                    open_trade["net_qty"] = net_qty
                # Flip: same order opens opposite direction
                if q > close_qty:
                    remaining = q - close_qty
                    open_trade = {
                        "tradingsymbol": symbol,
                        "exchange": exchange,
                        "product": product,
                        "direction": "SHORT",
                        "open_time": ts,
                        "entry_value_sum": remaining * p,
                        "entry_qty_sum": remaining,
                        "exit_value_sum": 0.0,
                        "exit_qty_sum": 0,
                        "entry_order_ids": [order_id],
                        "exit_order_ids": [],
                    }
                    net_qty = -remaining

        else:
            # Existing SHORT (net_qty < 0)
            abs_qty = abs(net_qty)
            if side == "SELL":
                open_trade["entry_value_sum"] += q * p
                open_trade["entry_qty_sum"] += q
                open_trade["entry_order_ids"].append(order_id)
                net_qty -= q
            else:
                close_qty = min(q, abs_qty)
                open_trade["exit_value_sum"] += close_qty * p
                open_trade["exit_qty_sum"] += close_qty
                open_trade["exit_order_ids"].append(order_id)
                net_qty += close_qty
                if net_qty == 0:
                    bt = _finalize_trade(open_trade, ts)
                    trades_out.append(bt)
                    open_trade = None
                else:
                    open_trade["net_qty"] = net_qty
                if q > close_qty:
                    remaining = q - close_qty
                    open_trade = {
                        "tradingsymbol": symbol,
                        "exchange": exchange,
                        "product": product,
                        "direction": "LONG",
                        "open_time": ts,
                        "entry_value_sum": remaining * p,
                        "entry_qty_sum": remaining,
                        "exit_value_sum": 0.0,
                        "exit_qty_sum": 0,
                        "entry_order_ids": [order_id],
                        "exit_order_ids": [],
                    }
                    net_qty = remaining

    if open_trade is not None:
        bt = _finalize_trade(open_trade, None)
        trades_out.append(bt)

    return trades_out, errors


def _finalize_trade(open_trade: Dict[str, Any], close_time: Optional[str]) -> BuiltTrade:
    """Build BuiltTrade from open_trade state; close_time None => OPEN."""
    entry_qty = open_trade["entry_qty_sum"]
    exit_qty = open_trade["exit_qty_sum"]
    entry_value = open_trade["entry_value_sum"]
    exit_value = open_trade["exit_value_sum"]
    avg_entry = entry_value / entry_qty if entry_qty else 0.0
    avg_exit = exit_value / exit_qty if exit_qty else 0.0
    direction = open_trade["direction"]
    net_qty = open_trade.get("net_qty", entry_qty - exit_qty)

    # When we're closing (close_time set), treat as CLOSED and net=0 regardless of numeric noise
    if close_time is not None:
        status = "CLOSED"
        net_qty = 0
        if direction == "LONG":
            realized = (avg_exit - avg_entry) * exit_qty
        else:
            realized = (avg_entry - avg_exit) * exit_qty
    elif net_qty == 0:
        status = "CLOSED"
        if direction == "LONG":
            realized = (avg_exit - avg_entry) * exit_qty
        else:
            realized = (avg_entry - avg_exit) * exit_qty
    else:
        status = "OPEN"
        realized = None

    trade_id = _make_trade_id(
        open_trade["tradingsymbol"],
        open_trade["open_time"],
        open_trade["direction"],
    )
    return BuiltTrade(
        trade_id=trade_id,
        tradingsymbol=open_trade["tradingsymbol"],
        exchange=open_trade["exchange"],
        product=open_trade["product"],
        direction=direction,
        status=status,
        open_time=open_trade["open_time"],
        close_time=close_time,
        qty_opened=entry_qty,
        qty_closed=exit_qty,
        avg_entry_price=round(avg_entry, 4),
        avg_exit_price=round(avg_exit, 4) if exit_qty else 0.0,
        realized_pnl=round(realized, 2) if realized is not None else None,
        entry_order_ids=list(open_trade["entry_order_ids"]),
        exit_order_ids=list(open_trade["exit_order_ids"]),
        net_quantity=net_qty,
    )


def _validate_trades(trades: List[BuiltTrade], orders: List[Dict[str, Any]]) -> List[str]:
    """Sanity checks: net position from orders matches trade state; qty/price guards."""
    errors: List[str] = []
    by_symbol: Dict[str, int] = defaultdict(int)
    for o in orders:
        q = o["filled_quantity"]
        if o["transaction_type"] == "BUY":
            by_symbol[o["tradingsymbol"]] += q
        else:
            by_symbol[o["tradingsymbol"]] -= q

    open_by_symbol: Dict[str, List[BuiltTrade]] = defaultdict(list)
    for t in trades:
        if t.status == "OPEN":
            open_by_symbol[t.tradingsymbol].append(t)
        if t.qty_opened <= 0:
            errors.append(f"Trade {t.trade_id}: qty_opened must be > 0, got {t.qty_opened}")
        if t.status == "CLOSED" and t.qty_closed != t.qty_opened:
            errors.append(f"Trade {t.trade_id}: CLOSED but qty_closed={t.qty_closed} != qty_opened={t.qty_opened}")
        if t.avg_entry_price <= 0:
            errors.append(f"Trade {t.trade_id}: avg_entry_price must be > 0, got {t.avg_entry_price}")
        if t.status == "CLOSED" and t.avg_exit_price <= 0:
            errors.append(f"Trade {t.trade_id}: CLOSED but avg_exit_price <= 0")

    for symbol, net_from_orders in by_symbol.items():
        opens = open_by_symbol.get(symbol, [])
        if net_from_orders == 0:
            if opens:
                errors.append(f"Symbol {symbol}: net from orders=0 but {len(opens)} OPEN trade(s)")
        else:
            if len(opens) != 1:
                errors.append(f"Symbol {symbol}: net={net_from_orders} but OPEN trades count={len(opens)} (expected 1)")
            elif opens[0].net_quantity != net_from_orders:
                errors.append(f"Symbol {symbol}: OPEN trade net_quantity={opens[0].net_quantity} != net from orders={net_from_orders}")

    return errors
