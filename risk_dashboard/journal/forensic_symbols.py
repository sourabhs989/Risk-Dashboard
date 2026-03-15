#!/usr/bin/env python3
"""
Forensic row-level analysis for CRUDEOILM26MARFUT and BANKNIFTY26MAR60000CE.
Read-only. Usage: python -m risk_dashboard.journal.forensic_symbols
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from risk_dashboard.journal.db import get_journal_connection

SYMBOLS = ["CRUDEOILM26MARFUT", "BANKNIFTY26MAR60000CE"]


def main() -> None:
    with get_journal_connection() as conn:
        for sym in SYMBOLS:
            print("=" * 80)
            print(f"SYMBOL: {sym}")
            print("=" * 80)
            rows = conn.execute(
                """SELECT id, source, trade_id, order_id, exchange_timestamp, transaction_type,
                          quantity, price, exchange, product
                   FROM executions WHERE tradingsymbol = ?
                   ORDER BY exchange_timestamp ASC, id ASC""",
                (sym,),
            ).fetchall()
            print(f"Total rows: {len(rows)}\n")
            if not rows:
                print("(no rows)\n")
                continue
            print("--- Full ledger (timestamp order) with running net ---")
            net = 0
            for r in rows:
                qty = r["quantity"]
                txn = (r["transaction_type"] or "").strip().upper()
                if txn == "BUY":
                    net += qty
                elif txn == "SELL":
                    net -= qty
                print(
                    f"  id={r['id']} source={r['source']!r} trade_id={r['trade_id']!r} "
                    f"order_id={r['order_id']!r} ts={r['exchange_timestamp']} "
                    f"{txn} qty={qty} price={r['price']} ex={r['exchange']} prod={r['product']}  -> running_net={net}"
                )
            print()
            # Source split
            csv_buy = sum(r["quantity"] for r in rows if (r["source"] or "").strip() == "csv_import" and (r["transaction_type"] or "").upper() == "BUY")
            csv_sell = sum(r["quantity"] for r in rows if (r["source"] or "").strip() == "csv_import" and (r["transaction_type"] or "").upper() == "SELL")
            kite_buy = sum(r["quantity"] for r in rows if (r["source"] or "").strip() == "kite" and (r["transaction_type"] or "").upper() == "BUY")
            kite_sell = sum(r["quantity"] for r in rows if (r["source"] or "").strip() == "kite" and (r["transaction_type"] or "").upper() == "SELL")
            print("--- Source totals ---")
            print(f"  csv_import: BUY={csv_buy} SELL={csv_sell} net={csv_buy - csv_sell}")
            print(f"  kite:       BUY={kite_buy} SELL={kite_sell} net={kite_buy - kite_sell}")
            print(f"  combined:   BUY={csv_buy + kite_buy} SELL={csv_sell + kite_sell} net={csv_buy + kite_buy - csv_sell - kite_sell}")
            print()
            # Order IDs and trade_ids for overlap check
            print("--- Order IDs by source ---")
            csv_orders = [(r["order_id"], r["exchange_timestamp"], r["transaction_type"], r["quantity"], r["price"]) for r in rows if (r["source"] or "").strip() == "csv_import"]
            kite_orders = [(r["order_id"], r["exchange_timestamp"], r["transaction_type"], r["quantity"], r["price"]) for r in rows if (r["source"] or "").strip() == "kite"]
            print(f"  csv_import rows: {len(csv_orders)}")
            for o in csv_orders:
                print(f"    order_id={o[0]} ts={o[1]} {o[2]} qty={o[3]} price={o[4]}")
            print(f"  kite rows: {len(kite_orders)}")
            for o in kite_orders:
                print(f"    order_id={o[0]} ts={o[1]} {o[2]} qty={o[3]} price={o[4]}")
            print()


if __name__ == "__main__":
    main()
