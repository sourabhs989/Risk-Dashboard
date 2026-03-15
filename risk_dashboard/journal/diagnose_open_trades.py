#!/usr/bin/env python3
"""
DB-level diagnosis: why CRUDEOILM26MARFUT, NIFTY2631024000CE, BANKNIFTY26MAR60000CE, NIFTY2630224200PE
still appear as open trades after repair + re-upload. Read-only; no writes.
Usage: python -m risk_dashboard.journal.diagnose_open_trades
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from risk_dashboard.journal.settings import JOURNAL_DB_PATH
from risk_dashboard.journal.db import get_journal_connection
from risk_dashboard.journal.repository import JournalRepository
from risk_dashboard.journal.trade_service import rebuild_trades_from_executions
from risk_dashboard.journal.order_trade_builder import build_trades_from_orders, preprocess_orders

SYMBOLS = [
    "CRUDEOILM26MARFUT",
    "NIFTY2631024000CE",
    "BANKNIFTY26MAR60000CE",
    "NIFTY2630224200PE",
]


def main() -> None:
    db_path = JOURNAL_DB_PATH.resolve()
    print("=" * 60)
    print("1. DB PATH VERIFICATION")
    print("=" * 60)
    print("Resolved JOURNAL_DB_PATH:", db_path)
    print("Exists:", db_path.exists())
    print("(Repair script, Streamlit app, and repository all use risk_dashboard.journal.settings.JOURNAL_DB_PATH)")
    print("(So they use the same DB if the same package/process is used; path is independent of CWD.)")
    print()

    with get_journal_connection() as conn:
        # 2. Executions per symbol
        print("=" * 60)
        print("2. PER-SYMBOL EXECUTION INVENTORY")
        print("=" * 60)
        for sym in SYMBOLS:
            rows = conn.execute(
                """SELECT id, trade_id, order_id, exchange_timestamp, tradingsymbol, exchange, product,
                          transaction_type, quantity, price, source, created_at
                   FROM executions WHERE tradingsymbol = ? ORDER BY exchange_timestamp, id""",
                (sym,),
            ).fetchall()
            print(f"\n--- {sym} ---")
            print(f"Row count: {len(rows)}")
            if not rows:
                print("(no rows)")
                continue
            buy_total = sum(r["quantity"] for r in rows if (r["transaction_type"] or "").upper() == "BUY")
            sell_total = sum(r["quantity"] for r in rows if (r["transaction_type"] or "").upper() == "SELL")
            net = buy_total - sell_total
            by_source = {}
            for r in rows:
                s = r["source"] or "NULL"
                by_source[s] = by_source.get(s, 0) + 1
            print(f"BUY total qty: {buy_total}  SELL total qty: {sell_total}  Net: {net}")
            print("By source:", by_source)
            for r in rows:
                print("  ", dict(r))

        # 3. Source breakdown (all executions)
        print("\n" + "=" * 60)
        print("3. SOURCE BREAKDOWN (ALL EXECUTIONS)")
        print("=" * 60)
        before = conn.execute(
            "SELECT source, COUNT(*) AS n FROM executions GROUP BY source"
        ).fetchall()
        for r in before:
            print(f"  source={r['source']!r}: {r['n']} rows")
        print()

        # 4. trade_id presence per symbol
        print("=" * 60)
        print("4. TRADE_ID PRESENCE PER SYMBOL")
        print("=" * 60)
        for sym in SYMBOLS:
            with_tid = conn.execute(
                "SELECT COUNT(*) AS n FROM executions WHERE tradingsymbol = ? AND trade_id IS NOT NULL AND trade_id != ''",
                (sym,),
            ).fetchone()["n"]
            without_tid = conn.execute(
                "SELECT COUNT(*) AS n FROM executions WHERE tradingsymbol = ? AND (trade_id IS NULL OR trade_id = '')",
                (sym,),
            ).fetchone()["n"]
            print(f"  {sym}: with trade_id={with_tid}, without trade_id={without_tid}")

    # 5. Builder input and output (using repo)
    print("\n" + "=" * 60)
    print("5. BUILDER INPUT AND OUTPUT (ORDER-LIKE ROWS PER SYMBOL)")
    print("=" * 60)
    repo = JournalRepository()
    order_like = repo.get_executions_as_order_like_list(from_date=None, to_date=None)
    for sym in SYMBOLS:
        sym_orders = [o for o in order_like if (o.get("tradingsymbol") or "").strip() == sym]
        sym_orders.sort(key=lambda x: x.get("exchange_timestamp") or "")
        print(f"\n--- {sym} ---")
        print(f"Order-like rows fed to builder: {len(sym_orders)}")
        if not sym_orders:
            print("(none)")
            continue
        buy = sum(o.get("filled_quantity") or 0 for o in sym_orders if (o.get("transaction_type") or "").upper() == "BUY")
        sell = sum(o.get("filled_quantity") or 0 for o in sym_orders if (o.get("transaction_type") or "").upper() == "SELL")
        print(f"BUY total: {buy}  SELL total: {sell}  Net: {buy - sell}")
        for i, o in enumerate(sym_orders):
            print(f"  [{i+1}] {o.get('exchange_timestamp')} {o.get('transaction_type')} qty={o.get('filled_quantity')} price={o.get('average_price')} order_id={o.get('order_id')}")
        eligible = preprocess_orders(sym_orders)
        built, errs = build_trades_from_orders(sym_orders)
        sym_built = [t for t in built if (t.tradingsymbol or "").strip() == sym]
        print(f"Built trades for symbol: {len(sym_built)}")
        for t in sym_built:
            print(f"  status={t.status} direction={t.direction} open_time={t.open_time} close_time={t.close_time} qty_opened={t.qty_opened} qty_closed={t.qty_closed} net_quantity={t.net_quantity} avg_entry={t.avg_entry_price} avg_exit={t.avg_exit_price} realized_pnl={t.realized_pnl}")
        if errs:
            print("  Builder errors:", errs)

    # 6. Trades table
    print("\n" + "=" * 60)
    print("6. TRADES TABLE STATE (these symbols)")
    print("=" * 60)
    with get_journal_connection() as conn:
        for sym in SYMBOLS:
            rows = conn.execute(
                "SELECT id, tradingsymbol, exchange, product, direction, entry_time, exit_time, status, net_quantity, total_entry_qty, total_exit_qty, avg_entry_price, avg_exit_price, realized_pnl FROM trades WHERE tradingsymbol = ?",
                (sym,),
            ).fetchall()
            print(f"\n  {sym}: {len(rows)} row(s)")
            for r in rows:
                print("   ", dict(r))

    # 7. Reconciliation flags
    print("\n" + "=" * 60)
    print("7. RECONCILIATION FLAGS STATE")
    print("=" * 60)
    with get_journal_connection() as conn:
        try:
            for sym in SYMBOLS:
                rows = conn.execute(
                    "SELECT id, flag_type, status, exchange, tradingsymbol, product, broker_quantity, journal_quantity, first_seen_at FROM reconciliation_flags WHERE tradingsymbol = ?",
                    (sym,),
                ).fetchall()
                print(f"  {sym}: {len(rows)} flag(s)")
                for r in rows:
                    print("   ", dict(r))
        except Exception as e:
            print("  (table may not exist or error)", e)

    print("\n" + "=" * 60)
    print("8. ROOT CAUSE PER SYMBOL / 9. MINIMAL FIX")
    print("=" * 60)
    print("(Infer from above: net qty in executions, builder output, trades table.)")
    print("(Broker positions: not queried here; check in app or API.)")


if __name__ == "__main__":
    main()
