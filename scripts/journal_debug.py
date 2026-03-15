#!/usr/bin/env python3
"""
Debug script: print last 20 executions, open trades, and plans for current month.

Run from project root:

  python scripts/journal_debug.py
"""
from __future__ import annotations

import sys
from pathlib import Path
from datetime import datetime

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from risk_dashboard.journal.db import init_journal_db
from risk_dashboard.journal.repository import JournalRepository
from risk_dashboard.journal.plan_service import get_plans_for_month


def main():
    init_journal_db()
    repo = JournalRepository()

    print("=== Last 20 executions ===")
    exs = repo.get_executions(limit=500)
    last_20 = exs[-20:] if len(exs) >= 20 else exs
    for e in reversed(last_20):
        print(f"  id={e.id} order_id={e.order_id} {e.exchange}:{e.tradingsymbol} {e.transaction_type} qty={e.quantity} @ {e.price} {e.exchange_timestamp}")

    print("\n=== Open trades ===")
    open_trades = repo.get_open_trades()
    for t in open_trades:
        print(f"  id={t.id} {t.exchange}:{t.tradingsymbol} {t.direction} net_qty={t.net_quantity} entry={t.entry_time}")

    print("\n=== Plans (current month) ===")
    ym = datetime.now().strftime("%Y-%m")
    plans = get_plans_for_month(ym)
    for p in plans:
        print(f"  id={p.id} {p.planned_date} {p.tradingsymbol} {p.direction} entry={p.planned_entry} sl={p.planned_sl} target={p.planned_target} rr={p.planned_rr} risk={p.max_risk_rupees}")


if __name__ == "__main__":
    main()
