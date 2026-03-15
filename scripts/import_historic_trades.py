#!/usr/bin/env python3
"""
One-time import: pull Kite orders (CURRENT DAY ONLY) and run grouping.

Do NOT run from Streamlit or on dashboard startup. Run manually from project root:

  python scripts/import_historic_trades.py

Requires: KITE_API_KEY, KITE_API_SECRET in .env and a valid access token.

IMPORTANT: Kite API (GET /orders) returns ONLY the current trading day's orders.
There is no API parameter for date range. So this script only ever sees today's orders.
For historic (past days): use the Journal page → "Import historic CSV" tab and upload
a Trade book CSV from Zerodha Console (Reports → Tradebook → Download CSV).
See risk_dashboard/journal/JOURNAL_HISTORIC_ANALYSIS.md for full analysis.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from risk_dashboard.journal.db import init_journal_db
from risk_dashboard.journal.repository import JournalRepository
from risk_dashboard.journal.sync_service import sync_executions_from_kite_orders
from risk_dashboard.journal.trade_service import run_grouping_for_recent_executions
from risk_dashboard.kite_auth import ensure_kite
from risk_dashboard.broker.kite_client import get_orders


def main():
    print("Initializing journal DB...")
    init_journal_db()

    print("Connecting to Kite...")
    try:
        kite = ensure_kite()
    except RuntimeError as e:
        print(f"Kite auth failed: {e}")
        sys.exit(1)

    print("Fetching orders (Kite API returns CURRENT DAY only; no historic date range)...")
    orders = get_orders(kite)
    print(f"  Fetched {len(orders)} orders (all are from today)")

    considered, inserted = sync_executions_from_kite_orders(
        orders,
        repo=JournalRepository(),
        nfo_only=True,
        days_back=7,
    )
    print(f"  Orders considered (NFO, COMPLETE, in window): {considered}")
    print(f"  New executions inserted: {inserted}")
    if considered == 0 and len(orders) > 0:
        print("  (If you have NFO orders today, check status=COMPLETE and exchange=NFO.)")

    print("Running trade grouping...")
    exec_count, trades_count, open_count = run_grouping_for_recent_executions(
        repo=JournalRepository(),
        from_date=None,
        to_date=None,
    )
    print(f"  Executions loaded: {exec_count}")
    print(f"  Trades upserted: {trades_count}")
    print(f"  Open trades: {open_count}")
    print("Done.")


if __name__ == "__main__":
    main()
