"""
Tests for order_trade_builder: order → trade lifecycle.
Run: pytest risk_dashboard/journal/test_order_trade_builder.py -v
"""
from __future__ import annotations

import pytest
from risk_dashboard.journal.order_trade_builder import (
    build_trades_from_orders,
    preprocess_orders,
    BuiltTrade,
)


def _o(order_id: str, symbol: str, ts: str, txn: str, qty: int, price: float, exchange: str = "NFO", product: str = "NRML"):
    return {
        "order_id": order_id,
        "tradingsymbol": symbol,
        "exchange_timestamp": ts,
        "transaction_type": txn,
        "filled_quantity": qty,
        "average_price": price,
        "exchange": exchange,
        "product": product,
        "status": "COMPLETE",
    }


def test_simple_long():
    """BUY 175 @ 2737.9 then SELL 175 @ 2750 → CLOSED, pnl positive."""
    orders = [
        _o("1", "SYMBOL", "2026-02-15T09:15:00", "BUY", 175, 2737.9),
        _o("2", "SYMBOL", "2026-02-15T10:00:00", "SELL", 175, 2750.0),
    ]
    trades, errs = build_trades_from_orders(orders)
    assert len(errs) == 0
    assert len(trades) == 1
    t = trades[0]
    assert t.status == "CLOSED"
    assert t.direction == "LONG"
    assert t.qty_opened == 175
    assert t.qty_closed == 175
    assert t.avg_entry_price == 2737.9
    assert t.avg_exit_price == 2750.0
    assert t.realized_pnl is not None
    assert t.realized_pnl == pytest.approx((2750.0 - 2737.9) * 175, rel=1e-2)


def test_scale_in():
    """BUY 100 @ 100, BUY 200 @ 110, SELL 300 @ 120 → avg_entry=106.67, pnl correct."""
    orders = [
        _o("1", "S", "2026-02-15T09:15:00", "BUY", 100, 100.0),
        _o("2", "S", "2026-02-15T09:20:00", "BUY", 200, 110.0),
        _o("3", "S", "2026-02-15T10:00:00", "SELL", 300, 120.0),
    ]
    trades, errs = build_trades_from_orders(orders)
    assert len(errs) == 0
    assert len(trades) == 1
    t = trades[0]
    assert t.status == "CLOSED"
    assert t.qty_opened == 300
    assert t.qty_closed == 300
    expected_avg_entry = (100 * 100 + 200 * 110) / 300
    assert t.avg_entry_price == pytest.approx(expected_avg_entry, rel=1e-3)
    assert t.avg_exit_price == 120.0
    expected_pnl = (120.0 - expected_avg_entry) * 300
    assert t.realized_pnl == pytest.approx(expected_pnl, rel=1e-2)


def test_partial_exit():
    """BUY 300, SELL 100, SELL 200 → closes on second sell."""
    orders = [
        _o("1", "S", "2026-02-15T09:15:00", "BUY", 300, 100.0),
        _o("2", "S", "2026-02-15T09:30:00", "SELL", 100, 102.0),
        _o("3", "S", "2026-02-15T10:00:00", "SELL", 200, 104.0),
    ]
    trades, errs = build_trades_from_orders(orders)
    assert len(errs) == 0
    assert len(trades) == 1
    t = trades[0]
    assert t.status == "CLOSED"
    assert t.qty_opened == 300
    assert t.qty_closed == 300
    # Weighted avg exit: (100*102 + 200*104)/300
    expected_avg_exit = (100 * 102 + 200 * 104) / 300
    assert t.avg_exit_price == pytest.approx(expected_avg_exit, rel=1e-3)
    assert t.realized_pnl is not None


def test_flip():
    """BUY 100, SELL 150 → close long 100 + open short 50."""
    orders = [
        _o("1", "S", "2026-02-15T09:15:00", "BUY", 100, 100.0),
        _o("2", "S", "2026-02-15T10:00:00", "SELL", 150, 105.0),
    ]
    trades, errs = build_trades_from_orders(orders)
    assert len(errs) == 0
    assert len(trades) == 2
    closed = [t for t in trades if t.status == "CLOSED"]
    open_t = [t for t in trades if t.status == "OPEN"]
    assert len(closed) == 1
    assert len(open_t) == 1
    assert closed[0].direction == "LONG"
    assert closed[0].qty_opened == 100
    assert closed[0].qty_closed == 100
    assert open_t[0].direction == "SHORT"
    assert open_t[0].net_quantity == -50
    assert open_t[0].qty_opened == 50


def test_short_flow():
    """SELL 200, BUY 200 → pnl computed correctly for short."""
    orders = [
        _o("1", "S", "2026-02-15T09:15:00", "SELL", 200, 100.0),
        _o("2", "S", "2026-02-15T10:00:00", "BUY", 200, 95.0),
    ]
    trades, errs = build_trades_from_orders(orders)
    assert len(errs) == 0
    assert len(trades) == 1
    t = trades[0]
    assert t.status == "CLOSED"
    assert t.direction == "SHORT"
    assert t.qty_opened == 200
    assert t.avg_entry_price == 100.0
    assert t.avg_exit_price == 95.0
    # Short: (entry - exit) * qty
    assert t.realized_pnl == pytest.approx((100.0 - 95.0) * 200, rel=1e-2)


def test_multiple_symbols():
    """Independent state per tradingsymbol."""
    orders = [
        _o("1", "A", "2026-02-15T09:15:00", "BUY", 100, 10.0),
        _o("2", "B", "2026-02-15T09:16:00", "SELL", 50, 20.0),
        _o("3", "A", "2026-02-15T10:00:00", "SELL", 100, 11.0),
        _o("4", "B", "2026-02-15T10:01:00", "BUY", 50, 19.0),
    ]
    trades, errs = build_trades_from_orders(orders)
    assert len(errs) == 0
    assert len(trades) == 2
    by_symbol = {}
    for t in trades:
        by_symbol.setdefault(t.tradingsymbol, []).append(t)
    assert "A" in by_symbol and len(by_symbol["A"]) == 1
    assert by_symbol["A"][0].status == "CLOSED" and by_symbol["A"][0].direction == "LONG"
    assert "B" in by_symbol and len(by_symbol["B"]) == 1
    assert by_symbol["B"][0].status == "CLOSED" and by_symbol["B"][0].direction == "SHORT"


def test_preprocess_filters():
    """Only COMPLETE and filled_quantity > 0."""
    raw = [
        _o("1", "S", "2026-02-15T09:15:00", "BUY", 100, 10.0),
        {"order_id": "2", "status": "PENDING", "tradingsymbol": "S", "exchange_timestamp": "2026-02-15T09:16:00", "transaction_type": "BUY", "filled_quantity": 50, "average_price": 10.0},
        _o("3", "S", "2026-02-15T09:17:00", "SELL", 0, 10.0),  # qty 0
    ]
    out = preprocess_orders(raw)
    assert len(out) == 1
    assert out[0]["order_id"] == "1"
