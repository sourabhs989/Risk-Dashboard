#!/usr/bin/env python3
"""
Repair: clear csv_import executions and rebuild trades.
Run before re-importing historic tradebook files after fixing trade_id dedup.

Usage:
  python -m risk_dashboard.journal.repair_csv_import              # clear all csv_import
  python -m risk_dashboard.journal.repair_csv_import BANKNIFTY26MAR64000CE
  python -m risk_dashboard.journal.repair_csv_import --symbol BANKNIFTY26MAR64000CE
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from risk_dashboard.journal.db import init_journal_db
from risk_dashboard.journal.repository import JournalRepository
from risk_dashboard.journal.trade_service import rebuild_trades_from_executions


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Clear csv_import executions and rebuild trades.",
        epilog="Examples: repair_csv_import | repair_csv_import BANKNIFTY26MAR64000CE | repair_csv_import -s NIFTY2630224200PE",
    )
    parser.add_argument(
        "symbol",
        nargs="?",
        default=None,
        help="Tradingsymbol to clear (e.g. BANKNIFTY26MAR64000CE). Omit to clear all csv_import.",
    )
    parser.add_argument("-s", "--symbol", dest="symbol_flag", default=None, help="Same as positional symbol")
    args = parser.parse_args()
    tradingsymbol = (args.symbol or args.symbol_flag or "").strip() or None

    init_journal_db()
    repo = JournalRepository()
    deleted = repo.clear_csv_import_executions(tradingsymbol=tradingsymbol)
    scope = f" for {tradingsymbol!r}" if tradingsymbol else ""
    print(f"Deleted {deleted} csv_import executions{scope}")
    _, trades_count, errors = rebuild_trades_from_executions(repo=repo)
    print(f"Rebuilt {trades_count} trades")
    if errors:
        print(f"Build warnings: {len(errors)}")
    print("Done. Re-upload your historic files via Journal V2 → Upload history.")


if __name__ == "__main__":
    main()
