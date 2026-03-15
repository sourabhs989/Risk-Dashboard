"""
Tests for execution_overlap_filter: cross-source de-overlap (csv_import vs kite).
Run: pytest risk_dashboard/journal/test_execution_overlap_filter.py -v
"""
from __future__ import annotations

import pytest
from risk_dashboard.journal.execution_overlap_filter import (
    filter_overlapping_kite_executions,
    SOURCE_CSV_IMPORT,
    SOURCE_KITE,
)
from risk_dashboard.journal.order_trade_builder import build_trades_from_orders


def _row(order_id: str, symbol: str, ts: str, txn: str, qty: int, price: float,
         source: str, execution_id: int, exchange: str = "MCX", product: str = "NRML"):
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
        "source": source,
        "execution_id": execution_id,
    }


def test_crudeoil_style_overlap():
    """
    CRUDEOILM26MARFUT-style: csv_import alone nets 0; kite rows at same timestamps overlap.
    After filter: only csv_import rows remain → net 0.
    """
    # csv_import: BUY 2 + SELL 2 (net 0)
    # kite: BUY 2 at same ts as csv BUY, SELL 2 at same ts as csv SELL (overlap)
    rows = [
        _row("O1", "CRUDEOIL", "2026-03-06T16:38:31", "BUY", 2, 7793.0, SOURCE_CSV_IMPORT, 1),
        _row("O2", "CRUDEOIL", "2026-03-10T09:00:27", "SELL", 2, 8262.0, SOURCE_CSV_IMPORT, 2),
        _row("K1", "CRUDEOIL", "2026-03-06T16:38:31+00:00", "BUY", 2, 7793.0, SOURCE_KITE, 10),
        _row("K2", "CRUDEOIL", "2026-03-10T09:00:27+00:00", "SELL", 2, 8262.0, SOURCE_KITE, 11),
    ]
    filtered, diag = filter_overlapping_kite_executions(rows)
    assert diag["total_excluded"] == 2
    assert diag["by_symbol"] == {"CRUDEOIL": 2}
    assert set(diag["excluded_execution_ids"]) == {10, 11}
    assert len(filtered) == 2
    assert all(f.get("source") == SOURCE_CSV_IMPORT for f in filtered)
    trades, _ = build_trades_from_orders(filtered)
    assert len(trades) == 1
    assert trades[0].status == "CLOSED"
    assert trades[0].net_quantity == 0


def test_banknifty_style_overlap():
    """
    BANKNIFTY26MAR60000CE-style: one kite SELL 90 overlaps csv_import SELL 60 + SELL 30 at same ts.
    After filter: kite excluded → net -150 (not -240).
    """
    rows = [
        _row("C1", "BANKNIFTY26MAR60000CE", "2026-03-04T15:12:28", "SELL", 30, 673.9, SOURCE_CSV_IMPORT, 1, "NFO"),
        _row("C2", "BANKNIFTY26MAR60000CE", "2026-03-04T15:12:28", "SELL", 30, 673.9, SOURCE_CSV_IMPORT, 2, "NFO"),
        _row("C3", "BANKNIFTY26MAR60000CE", "2026-03-06T14:43:31", "SELL", 60, 414.0, SOURCE_CSV_IMPORT, 3, "NFO"),
        _row("C4", "BANKNIFTY26MAR60000CE", "2026-03-06T14:43:31", "SELL", 30, 414.0, SOURCE_CSV_IMPORT, 4, "NFO"),
        _row("K1", "BANKNIFTY26MAR60000CE", "2026-03-06T14:43:31+00:00", "SELL", 90, 414.0, SOURCE_KITE, 10, "NFO"),
    ]
    filtered, diag = filter_overlapping_kite_executions(rows)
    assert diag["total_excluded"] == 1
    assert diag["by_symbol"] == {"BANKNIFTY26MAR60000CE": 1}
    assert diag["excluded_execution_ids"] == [10]
    assert len(filtered) == 4
    trades, _ = build_trades_from_orders(filtered)
    assert len(trades) == 1
    assert trades[0].status == "OPEN"
    assert trades[0].direction == "SHORT"
    assert trades[0].net_quantity == 150
    assert trades[0].qty_opened == 150


def test_kite_only_kept_when_no_csv_overlap():
    """Kite row at a timestamp where csv_import has no row is kept."""
    rows = [
        _row("C1", "SYM", "2026-03-01T10:00:00", "BUY", 10, 100.0, SOURCE_CSV_IMPORT, 1),
        _row("K1", "SYM", "2026-03-02T11:00:00", "SELL", 10, 105.0, SOURCE_KITE, 10),
    ]
    filtered, diag = filter_overlapping_kite_executions(rows)
    assert diag["total_excluded"] == 0
    assert len(filtered) == 2
    trades, _ = build_trades_from_orders(filtered)
    assert len(trades) == 1
    assert trades[0].status == "CLOSED"


def test_timestamp_normalization():
    """Kite ts with +00:00 matches csv_import ts without suffix."""
    rows = [
        _row("C1", "S", "2026-03-06T16:38:31", "BUY", 1, 100.0, SOURCE_CSV_IMPORT, 1),
        _row("K1", "S", "2026-03-06T16:38:31+00:00", "BUY", 1, 100.0, SOURCE_KITE, 10),
    ]
    filtered, diag = filter_overlapping_kite_executions(rows)
    assert diag["total_excluded"] == 1
    assert len(filtered) == 1
    assert filtered[0]["source"] == SOURCE_CSV_IMPORT
