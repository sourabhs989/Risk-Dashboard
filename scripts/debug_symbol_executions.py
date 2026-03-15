#!/usr/bin/env python3
"""
Print executions and trades for a symbol (e.g. NAUKRI26FEBFUT) from the journal DB.
Usage (from repo root):
  python scripts/debug_symbol_executions.py NAUKRI26FEBFUT
  python scripts/debug_symbol_executions.py NAUKRI   # partial match
"""
from __future__ import annotations

import sys
from pathlib import Path

repo_root = Path(__file__).resolve().parent.parent
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

from risk_dashboard.journal.db import init_journal_db, get_journal_connection


def main() -> None:
    symbol_filter = (sys.argv[1] or "").strip().upper()
    if not symbol_filter:
        print("Usage: python scripts/debug_symbol_executions.py SYMBOL")
        sys.exit(1)

    init_journal_db()
    with get_journal_connection() as conn:
        # Executions: match symbol containing filter (e.g. NAUKRI matches NAUKRI26FEBFUT)
        execs = conn.execute(
            "SELECT id, order_id, exchange_timestamp, tradingsymbol, transaction_type, quantity, price, product, source FROM executions WHERE tradingsymbol LIKE ? ORDER BY exchange_timestamp ASC, id ASC",
            (f"%{symbol_filter}%",),
        ).fetchall()
        print(f"Executions for symbol containing '{symbol_filter}': {len(execs)}")
        for r in execs:
            print(f"  id={r['id']} order_id={r['order_id']} ts={r['exchange_timestamp']} {r['tradingsymbol']} {r['transaction_type']} qty={r['quantity']} @ {r['price']} product={r['product']} source={r['source']}")

        trades = conn.execute(
            "SELECT id, tradingsymbol, exchange, product, direction, entry_time, exit_time, status, net_quantity, total_entry_qty, total_exit_qty FROM trades WHERE tradingsymbol LIKE ? ORDER BY entry_time ASC",
            (f"%{symbol_filter}%",),
        ).fetchall()
        print(f"\nTrades for symbol containing '{symbol_filter}': {len(trades)}")
        for r in trades:
            print(f"  id={r['id']} {r['tradingsymbol']} {r['direction']} status={r['status']} net_qty={r['net_quantity']} entry_qty={r['total_entry_qty']} exit_qty={r['total_exit_qty']} entry_time={r['entry_time']} exit_time={r['exit_time']}")

    print("\nDone. If BUY executions are missing, re-upload CSV (fix now allows multiple fills with same order_id/ts/qty/price). Then run Rebuild trades.")


if __name__ == "__main__":
    main()
