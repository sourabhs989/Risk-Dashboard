#!/usr/bin/env python3
"""
Runs the journal pipeline (DB init → CSV import → grouping → readback) to verify it works.
No UI. Run from project root: python scripts/journal_pipeline_debug.py

Uses a minimal inline CSV so no file is required. Optionally pass a path to test with a real file:
  python scripts/journal_pipeline_debug.py path/to/file.xlsx
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Minimal CSV that matches our column aliases (date, symbol, exchange, transaction type, qty, price)
SAMPLE_CSV = """order time,trading symbol,exchange,transaction type,quantity,price
2024-06-01 10:00:00,NIFTY24JUNFUT,NFO,BUY,25,24200.5
2024-06-01 10:05:00,NIFTY24JUNFUT,NFO,SELL,25,24250.0
2024-06-02 09:15:00,BANKNIFTY24JUNFUT,NFO,SELL,15,52000.0
2024-06-02 14:30:00,BANKNIFTY24JUNFUT,NFO,BUY,15,51900.0
"""


def main():
    from risk_dashboard.journal.db import init_journal_db
    from risk_dashboard.journal.repository import JournalRepository
    from risk_dashboard.journal.csv_import import import_executions_from_csv, xlsx_to_csv_string
    from risk_dashboard.journal.trade_service import run_grouping_for_recent_executions
    from risk_dashboard.journal.settings import JOURNAL_DB_PATH

    print("1. DB path:", JOURNAL_DB_PATH)
    print("2. Initializing DB...")
    init_journal_db()
    repo = JournalRepository()

    if len(sys.argv) > 1:
        path = Path(sys.argv[1])
        if not path.exists():
            print("File not found:", path)
            sys.exit(1)
        raw = path.read_bytes()
        if path.suffix.lower() == ".xlsx":
            content = xlsx_to_csv_string(raw)
        else:
            content = raw.decode("utf-8", errors="replace")
        print("3. Importing from file:", path.name)
    else:
        content = SAMPLE_CSV
        print("3. Importing from inline sample CSV (4 rows)")

    parsed, inserted, errors, debug = import_executions_from_csv(
        content, repo=repo, nfo_only=True
    )
    print(f"   Parsed={parsed}, Inserted={inserted}, Errors={len(errors)}")
    if errors:
        for e in errors[:5]:
            print("   -", e)

    print("4. Running grouping (executions → trades)...")
    exec_loaded, trades_upserted, open_count = run_grouping_for_recent_executions(repo=repo)
    print(f"   Executions loaded={exec_loaded}, Trades upserted={trades_upserted}, Open={open_count}")

    print("5. Readback: executions and trades from DB")
    executions = repo.get_executions(limit=50)
    trades = repo.get_trades(limit=50)
    print(f"   Executions in DB: {len(executions)}")
    print(f"   Trades in DB: {len(trades)}")
    if executions:
        e = executions[0]
        print(f"   Sample execution: {e.exchange}:{e.tradingsymbol} {e.transaction_type} qty={e.quantity} @ {e.price} {e.exchange_timestamp[:19]}")
    if trades:
        t = trades[0]
        print(f"   Sample trade: {t.exchange}:{t.tradingsymbol} {t.direction} entry={t.entry_time[:19]} status={t.status} pnl={t.realized_pnl}")

    # Pass if we have data (inserted can be 0 on re-run due to idempotent upsert)
    ok = len(executions) > 0 and len(trades) > 0
    print("6. Pipeline check:", "PASS" if ok else "FAIL")
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
