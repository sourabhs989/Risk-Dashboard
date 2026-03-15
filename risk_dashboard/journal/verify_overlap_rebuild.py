#!/usr/bin/env python3
"""Verify overlap filter and rebuild: CRUDEOIL net 0, BANKNIFTY net -150."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from risk_dashboard.journal.repository import JournalRepository
from risk_dashboard.journal.execution_overlap_filter import filter_overlapping_kite_executions
from risk_dashboard.journal.order_trade_builder import build_trades_from_orders

SYMBOLS = ["CRUDEOILM26MARFUT", "BANKNIFTY26MAR60000CE"]


def main():
    repo = JournalRepository()
    order_like = repo.get_executions_as_order_like_list(from_date=None, to_date=None)
    filtered, diag = filter_overlapping_kite_executions(order_like)
    print("Overlap filter diagnostics:", diag)
    print()
    for sym in SYMBOLS:
        sym_rows = [r for r in filtered if (r.get("tradingsymbol") or "").strip() == sym]
        buy = sum(r["filled_quantity"] for r in sym_rows if (r.get("transaction_type") or "").upper() == "BUY")
        sell = sum(r["filled_quantity"] for r in sym_rows if (r.get("transaction_type") or "").upper() == "SELL")
        net = buy - sell
        print(f"  {sym} after filter: {len(sym_rows)} rows, BUY={buy} SELL={sell} net={net}")
    built, errs = build_trades_from_orders(filtered)
    for t in built:
        if t.tradingsymbol in SYMBOLS:
            print(f"  Built: {t.tradingsymbol} status={t.status} net_quantity={t.net_quantity}")
    print()
    print("Expected: CRUDEOILM26MARFUT net 0, BANKNIFTY26MAR60000CE net -150")
    return 0


if __name__ == "__main__":
    sys.exit(main())
