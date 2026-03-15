#!/usr/bin/env python3
"""
Run daily instrument sync (fetch Kite instruments dump, upsert to DB).
Use before market hours or as part of daily cron.

Usage (from repo root, with Kite token configured):
  python scripts/run_instrument_sync.py
"""
from __future__ import annotations

import sys
from pathlib import Path

repo_root = Path(__file__).resolve().parent.parent
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

from risk_dashboard.journal.db import init_journal_db
from risk_dashboard.kite_auth import ensure_kite
from risk_dashboard.journal.instrument_sync import run_daily_instrument_sync


def main() -> None:
    init_journal_db()
    kite = ensure_kite()
    result = run_daily_instrument_sync(kite)
    if result.get("status") == "SUCCESS":
        print(
            f"Instrument sync OK: processed={result['records_processed']} "
            f"inserted={result['records_inserted']} updated={result['records_updated']}"
        )
    else:
        print(f"Instrument sync FAILED: {result.get('error', 'unknown')}")
        sys.exit(1)


if __name__ == "__main__":
    main()
