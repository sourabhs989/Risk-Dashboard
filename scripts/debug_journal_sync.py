#!/usr/bin/env python3
"""
Debug script: inspect Kite orders and the journal sync/trades pipeline.

Usage (from repo root, with Kite token configured):
  python scripts/debug_journal_sync.py              # print orders + filtered, no DB write
  python scripts/debug_journal_sync.py --sync      # run sync + grouping, then print DB state

Checks:
  1) Does kite.orders() return any data? (raw count + sample)
  2) After applying sync filters (COMPLETE, 2-day window; no exchange filter), how many orders qualify?
  3) If --sync: how many executions inserted, trades upserted, and what the dashboard would show
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

repo_root = Path(__file__).resolve().parent.parent
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

from risk_dashboard.kite_auth import ensure_kite
from risk_dashboard.broker.kite_client import get_orders
from risk_dashboard.journal.settings import SYNC_DAYS_BACK
from risk_dashboard.journal.sync_service import (
    COMPLETE_STATUSES,
    _parse_ts,
    _order_in_sync_window,
    sync_executions_from_kite_orders,
)
from risk_dashboard.journal.trade_service import run_grouping_for_recent_executions
from risk_dashboard.journal.repository import JournalRepository
from risk_dashboard.journal.db import init_journal_db, get_journal_connection


def _sync_window():
    now_utc = datetime.now(timezone.utc)
    from_dt = now_utc - timedelta(days=SYNC_DAYS_BACK)
    to_dt = now_utc
    return from_dt, to_dt


def main() -> None:
    parser = argparse.ArgumentParser(description="Debug Kite orders and journal sync/trades.")
    parser.add_argument(
        "--sync",
        action="store_true",
        help="Run sync + grouping and print DB state (executions/trades for today).",
    )
    parser.add_argument("--verbose", action="store_true", help="Print full order payloads (first 3).")
    args = parser.parse_args()

    print("=" * 60)
    print("1) KITE ORDERS – raw response")
    print("=" * 60)

    try:
        kite = ensure_kite()
    except RuntimeError as e:
        print(f"Auth failed: {e}")
        sys.exit(1)

    orders = get_orders(kite)
    print(f"  kite.orders() returned: {len(orders)} order(s)")

    if not orders:
        print("  No orders returned by Kite. Possible reasons:")
        print("    - Kite API returns only orders for the current day (or recent window).")
        print("    - No orders placed in that window.")
        print("  Cannot proceed with sync filters.")
        sys.exit(0)

    # Sample: keys and one full order
    sample = orders[0]
    if isinstance(sample, dict):
        print(f"  Keys in each order: {list(sample.keys())}")
        if args.verbose:
            for i, o in enumerate(orders[:3]):
                print(f"\n  --- Order[{i}] ---")
                print(json.dumps(o, default=str, indent=2))
        else:
            print("\n  First order (summary):")
            print(f"    order_id: {sample.get('order_id')}")
            print(f"    status: {sample.get('status')}")
            print(f"    exchange: {sample.get('exchange')}")
            print(f"    tradingsymbol: {sample.get('tradingsymbol')}")
            print(f"    exchange_timestamp: {sample.get('exchange_timestamp')}")
            print(f"    order_timestamp: {sample.get('order_timestamp')}")
            print(f"    transaction_type: {sample.get('transaction_type')}")
            print(f"    quantity/filled_quantity: {sample.get('quantity')} / {sample.get('filled_quantity')}")
            print(f"    average_price: {sample.get('average_price')}")
    else:
        print(f"  Unexpected type: {type(sample)}; value: {sample}")

    print("\n" + "=" * 60)
    print("2) SYNC FILTERS – per-order (which filter fails)")
    print("=" * 60)

    from_dt, to_dt = _sync_window()
    print(f"  Sync window: from_dt={from_dt.isoformat()}")
    print(f"               to_dt  ={to_dt.isoformat()} (SYNC_DAYS_BACK={SYNC_DAYS_BACK})")
    print(f"  Status filter: must be in {COMPLETE_STATUSES}")
    print("  No exchange filter (all exchanges included).")
    print()

    filtered = []
    for i, o in enumerate(orders):
        if not isinstance(o, dict):
            print(f"  Order[{i}]: skip (not a dict)")
            continue

        order_id = o.get("order_id", "")
        symbol = (o.get("tradingsymbol") or "")[:20]
        status_raw = o.get("status") or ""
        status = (status_raw or "").strip().upper()
        ts_raw = o.get("exchange_timestamp") or o.get("order_timestamp") or ""
        parsed_ts = _parse_ts(ts_raw)
        in_window = _order_in_sync_window(o, from_dt, to_dt) if parsed_ts is not None else False

        status_ok = status in COMPLETE_STATUSES

        fail_reasons = []
        if not status_ok:
            fail_reasons.append(f"status={status_raw!r} (need {COMPLETE_STATUSES})")
        if not in_window:
            if not ts_raw:
                fail_reasons.append("sync_window: no exchange_timestamp or order_timestamp")
            elif parsed_ts is None:
                fail_reasons.append(f"sync_window: ts={ts_raw!r} -> could not parse (window {from_dt.date().isoformat()} .. {to_dt.date().isoformat()})")
            else:
                fail_reasons.append(
                    f"sync_window: ts={ts_raw!r} -> {parsed_ts.isoformat()} outside window ({from_dt.isoformat()} .. {to_dt.isoformat()})"
                )

        if status_ok and in_window:
            filtered.append(o)
            print(f"  Order[{i}] order_id={order_id} {symbol!r}: PASS (all filters)")
        else:
            print(f"  Order[{i}] order_id={order_id} {symbol!r}: FAIL")
            for r in fail_reasons:
                print(f"    - {r}")

    print()
    print(f"  Summary: {len(filtered)} order(s) pass all filters.")
    if filtered:
        print("  Passing orders (order_id, tradingsymbol, exchange_timestamp, status, exchange):")
        for o in filtered[:15]:
            ts = o.get("exchange_timestamp") or o.get("order_timestamp") or ""
            print(f"    {o.get('order_id')} | {o.get('tradingsymbol')} | {ts} | {o.get('status')} | {o.get('exchange')}")
        if len(filtered) > 15:
            print(f"    ... and {len(filtered) - 15} more")
    else:
        print("  None pass. Sync would insert 0 executions. See FAIL lines above for which filter failed per order.")

    if args.sync:
        print("\n" + "=" * 60)
        print("3) RUN SYNC + GROUPING")
        print("=" * 60)
        init_journal_db()
        considered, inserted = sync_executions_from_kite_orders(orders)
        print(f"  sync_executions_from_kite_orders: considered={considered}, inserted={inserted}")
        exec_loaded, trades_upserted, open_count = run_grouping_for_recent_executions()
        print(f"  run_grouping_for_recent_executions: executions_loaded={exec_loaded}, trades_upserted={trades_upserted}, open_count={open_count}")

        print("\n" + "=" * 60)
        print("4) DB STATE (what the dashboard reads)")
        print("=" * 60)
        today = datetime.now().date().isoformat()
        repo = JournalRepository()
        with get_journal_connection() as conn:
            exec_today = conn.execute(
                "SELECT COUNT(*) AS n FROM executions WHERE date(exchange_timestamp) = ?",
                (today,),
            ).fetchone()["n"]
            trades_today = conn.execute(
                "SELECT COUNT(*) AS n FROM trades WHERE date(entry_time) = ?",
                (today,),
            ).fetchone()["n"]
        print(f"  Executions with exchange_timestamp date = {today}: {exec_today}")
        print(f"  Trades with entry_time date = {today}: {trades_today}")

        open_rows = repo.get_trades_for_display(from_date=today, to_date=today, status="OPEN")
        closed_rows = repo.get_trades_for_display(from_date=today, to_date=today, status="CLOSED")
        print(f"  get_trades_for_display(today, today): OPEN={len(open_rows)}, CLOSED={len(closed_rows)}")
        print("  These are the rows the Journal Trades tab shows for date range [today, today].")
        if open_rows or closed_rows:
            print("  Sample OPEN:", open_rows[0] if open_rows else "—")
            print("  Sample CLOSED:", closed_rows[0] if closed_rows else "—")
    else:
        print("\n  (Use --sync to run sync + grouping and print DB state.)")

    print("\n" + "=" * 60)
    print("See risk_dashboard/journal/SYNC_FLOW.md for orders → executions → trades → dashboard.")
    print("=" * 60)


if __name__ == "__main__":
    main()
