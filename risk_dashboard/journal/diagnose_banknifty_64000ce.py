#!/usr/bin/env python3
"""
Diagnose why BANKNIFTY26MAR64000CE (broker +300) is missing from journal open trades.
Read-only. No code changes.
Usage: python -m risk_dashboard.journal.diagnose_banknifty_64000ce
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from risk_dashboard.journal.db import get_journal_connection
from risk_dashboard.journal.repository import JournalRepository
from risk_dashboard.journal.execution_overlap_filter import filter_overlapping_kite_executions
from risk_dashboard.journal.order_trade_builder import build_trades_from_orders, _build_trades_for_symbol, _order_key
from risk_dashboard.storage.deleted_positions import (
    get_deleted_position_keys,
    is_position_key_deleted,
    build_position_key_from_built_trade,
)

SYMBOL = "BANKNIFTY26MAR64000CE"


def step1_execution_inventory() -> None:
    print("=" * 80)
    print("STEP 1 — EXECUTION INVENTORY")
    print("=" * 80)
    print(f"tradingsymbol = {SYMBOL!r}")
    print()
    with get_journal_connection() as conn:
        rows = conn.execute(
            """SELECT id, source, trade_id, order_id, exchange_timestamp, transaction_type,
                      quantity, price, product
               FROM executions WHERE tradingsymbol = ?
               ORDER BY exchange_timestamp ASC, id ASC""",
            (SYMBOL,),
        ).fetchall()
    print(f"Total rows: {len(rows)}\n")
    if not rows:
        print("(no rows)\n")
        return
    print("All rows (exchange_timestamp order):")
    print("-" * 80)
    buy_total = 0
    sell_total = 0
    for r in rows:
        qty = r["quantity"]
        txn = (r["transaction_type"] or "").strip().upper()
        if txn == "BUY":
            buy_total += qty
        elif txn == "SELL":
            sell_total += qty
        print(
            f"  id={r['id']} source={r['source']!r} trade_id={r['trade_id']!r} "
            f"order_id={r['order_id']!r} exchange_timestamp={r['exchange_timestamp']} "
            f"transaction_type={r['transaction_type']} quantity={qty} price={r['price']} product={r['product']!r}"
        )
    net = buy_total - sell_total
    print("-" * 80)
    print(f"BUY total: {buy_total}")
    print(f"SELL total: {sell_total}")
    print(f"net qty: {net}")
    print()


def step2_overlap_filter() -> None:
    print("=" * 80)
    print("STEP 2 — CHECK OVERLAP FILTER")
    print("=" * 80)
    repo = JournalRepository()
    order_like = repo.get_executions_as_order_like_list(from_date=None, to_date=None)
    sym_rows = [o for o in order_like if (o.get("tradingsymbol") or "").strip() == SYMBOL]
    csv_count = sum(1 for o in sym_rows if (o.get("source") or "").strip() == "csv_import")
    kite_count = sum(1 for o in sym_rows if (o.get("source") or "").strip() == "kite")

    filtered, diag = filter_overlapping_kite_executions(order_like)
    sym_after = [o for o in filtered if (o.get("tradingsymbol") or "").strip() == SYMBOL]
    kite_after = sum(1 for o in sym_after if (o.get("source") or "").strip() == "kite")
    excluded_for_symbol = diag.get("by_symbol", {}).get(SYMBOL, 0)

    print(f"Symbol {SYMBOL}:")
    print(f"  csv_import rows: {csv_count}")
    print(f"  kite rows (before filter): {kite_count}")
    print(f"  kite rows excluded (overlap with csv_import): {excluded_for_symbol}")
    print(f"  kite rows after filter: {kite_after}")
    print(f"  Total rows after filter (passed to builder): {len(sym_after)}")
    if diag.get("excluded_execution_ids"):
        sym_excluded = [eid for eid in diag["excluded_execution_ids"]]
        print(f"  (Global excluded execution_ids count: {len(diag['excluded_execution_ids'])})")
    print()


def step3_builder_input() -> None:
    print("=" * 80)
    print("STEP 3 — CHECK TRADE BUILDER INPUT")
    print("=" * 80)
    repo = JournalRepository()
    order_like = repo.get_executions_as_order_like_list(from_date=None, to_date=None)
    filtered, _ = filter_overlapping_kite_executions(order_like)
    sym_rows = [o for o in filtered if (o.get("tradingsymbol") or "").strip() == SYMBOL]
    sym_rows.sort(key=lambda x: x.get("exchange_timestamp") or "")

    print(f"Rows passed to build_trades_from_orders() for {SYMBOL}: {len(sym_rows)}")
    if not sym_rows:
        print("Zero rows reach the builder.")
        print("Reason: either no executions for this symbol in DB, or all kite rows were")
        print("excluded by the overlap filter (same symbol+timestamp+side as csv_import).")
        print()
        return
    print()
    for i, o in enumerate(sym_rows):
        print(
            f"  [{i+1}] source={o.get('source')!r} exchange_timestamp={o.get('exchange_timestamp')} "
            f"transaction_type={o.get('transaction_type')} filled_quantity={o.get('filled_quantity')} "
            f"average_price={o.get('average_price')} order_id={o.get('order_id')!r} execution_id={o.get('execution_id')}"
        )
    print()


def step4_builder_result() -> None:
    print("=" * 80)
    print("STEP 4 — CHECK IF TRADE WAS CLOSED (BUILDER RESULT)")
    print("=" * 80)
    repo = JournalRepository()
    order_like = repo.get_executions_as_order_like_list(from_date=None, to_date=None)
    filtered, _ = filter_overlapping_kite_executions(order_like)
    sym_rows = [o for o in filtered if (o.get("tradingsymbol") or "").strip() == SYMBOL]
    sym_rows.sort(key=_order_key)

    if not sym_rows:
        print("No rows for this symbol after filter; builder receives nothing for it.")
        print()
        return

    # Running net and open/close points (mirror _build_trades_for_symbol)
    print("Running net quantity and trade open/close points:")
    print("-" * 80)
    net_qty = 0
    for o in sym_rows:
        side = (o.get("transaction_type") or "").strip().upper()
        q = int(o.get("filled_quantity") or 0)
        prev = net_qty
        if side == "BUY":
            net_qty += q
        else:
            net_qty -= q
        open_close = ""
        if prev == 0 and net_qty != 0:
            open_close = " -> TRADE OPENS"
        elif prev != 0 and net_qty == 0:
            open_close = " -> TRADE CLOSES"
        print(
            f"  {o.get('exchange_timestamp')} {side} qty={q}  running_net: {prev} -> {net_qty}{open_close}"
        )
    print("-" * 80)
    print(f"Final running net: {net_qty}")
    print()

    # Actual builder output for this symbol (run on full filtered list, then filter)
    built, errs = build_trades_from_orders(filtered)
    sym_built = [t for t in built if (t.tradingsymbol or "").strip() == SYMBOL]
    print("Builder output for this symbol:")
    print(f"  Trades built: {len(sym_built)}")
    for t in sym_built:
        print(
            f"  status={t.status} direction={t.direction} open_time={t.open_time} "
            f"close_time={t.close_time} qty_opened={t.qty_opened} qty_closed={t.qty_closed} "
            f"net_quantity={t.net_quantity} avg_entry={t.avg_entry_price} avg_exit={t.avg_exit_price}"
        )
    if errs:
        print("  Builder errors:", errs)
    print()


def step5_expiry_and_recon() -> None:
    print("=" * 80)
    print("STEP 5 — CHECK EXPIRY / RECONCILIATION LOGIC")
    print("=" * 80)
    with get_journal_connection() as conn:
        trades = conn.execute(
            """SELECT id, tradingsymbol, exchange, product, direction, entry_time, exit_time, status,
                      closed_reason, closed_at, recon_status, recon_notes, expiry_date
               FROM trades WHERE tradingsymbol = ?""",
            (SYMBOL,),
        ).fetchall()
        flags = conn.execute(
            """SELECT id, flag_type, status, exchange, tradingsymbol, product, broker_quantity,
                      journal_quantity, first_seen_at, resolved_at
               FROM reconciliation_flags WHERE tradingsymbol = ?""",
            (SYMBOL,),
        ).fetchall()

    print("Trades table (this symbol):")
    if not trades:
        print("  (no rows — trade never written or was removed)")
    else:
        for r in trades:
            print(f"  {dict(r)}")
    print("Reconciliation flags (this symbol):")
    if not flags:
        print("  (none)")
    else:
        for r in flags:
            print(f"  {dict(r)}")
    print("Note: expiry_recon only closes OPEN trades where expiry_date < today and broker has no position.")
    print("recon_detection only creates/updates flags; it does not close trades.")
    print("dashboard_sync runs: sync -> rebuild_trades_from_executions -> enrich -> expiry_recon -> recon_check.")
    print()


def step6_deleted_positions() -> None:
    print("=" * 80)
    print("STEP 6 — CHECK DELETED POSITIONS FILTER")
    print("=" * 80)
    repo = JournalRepository()
    order_like = repo.get_executions_as_order_like_list(from_date=None, to_date=None)
    filtered, _ = filter_overlapping_kite_executions(order_like)
    built, _ = build_trades_from_orders(filtered)
    sym_built = [t for t in built if (t.tradingsymbol or "").strip() == SYMBOL]

    deleted_keys = get_deleted_position_keys()
    print(f"Deleted position keys (global) count: {len(deleted_keys)}")
    for t in sym_built:
        key = build_position_key_from_built_trade(t)
        is_del = is_position_key_deleted(key, deleted_keys)
        print(f"  Built trade: {t.tradingsymbol} {t.direction} qty={t.qty_opened} -> position_key={key!r} -> deleted={is_del}")
    if not sym_built:
        print("  (no built trade for this symbol to check)")
    print()


def output_summary() -> None:
    print("=" * 80)
    print("OUTPUT — SUMMARY FOR BANKNIFTY26MAR64000CE")
    print("=" * 80)
    print("1. Execution ledger: see STEP 1 (all rows, BUY/SELL/net).")
    print("2. Overlap filter: see STEP 2 (csv_import vs kite, kite excluded).")
    print("3. Rows sent to builder: see STEP 3 (after overlap filter).")
    print("4. Builder result: see STEP 4 (running net, open/close, final status).")
    print("5. Expiry/recon: see STEP 5 (trades table + reconciliation_flags).")
    print("6. Root cause: infer from above.")
    print("   - If executions net +300 but builder gets 0 rows -> overlap removed all kite rows;")
    print("     csv_import may have same (symbol, timestamp, side) so only csv rows remain.")
    print("   - If builder gets rows but net goes to 0 -> builder closed the trade (SELL matched).")
    print("   - If builder outputs OPEN but trade missing in table -> deleted_positions filter.")
    print("   - If trade exists as CLOSED with closed_reason=EXPIRED -> expiry_recon closed it.")
    print()


def main() -> None:
    step1_execution_inventory()
    step2_overlap_filter()
    step3_builder_input()
    step4_builder_result()
    step5_expiry_and_recon()
    step6_deleted_positions()
    output_summary()


if __name__ == "__main__":
    main()
