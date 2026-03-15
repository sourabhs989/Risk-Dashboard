#!/usr/bin/env python3
"""
Backfill expiry metadata for open derivative trades.
Run after instrument sync to enrich trades that were created before the new pipeline.

Usage (from repo root):
  python scripts/backfill_expiry_metadata.py

Requires: instrument_master_current populated (run instrument sync first).
"""
from __future__ import annotations

import sys
from pathlib import Path

repo_root = Path(__file__).resolve().parent.parent
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

from risk_dashboard.journal.db import init_journal_db
from risk_dashboard.journal.trade_enrichment import backfill_expiry_metadata


def main() -> None:
    init_journal_db()
    count = backfill_expiry_metadata()
    print(f"Backfill complete: enriched {count} open trades with expiry metadata.")


if __name__ == "__main__":
    main()
