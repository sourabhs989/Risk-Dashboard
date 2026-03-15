#!/usr/bin/env python3
"""
Run reconciliation health check (broker vs journal).
Use after manual CSV upload to verify state or trigger flag auto-resolution.

Usage (from repo root, with Kite token):
  python scripts/run_recon_check.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

repo_root = Path(__file__).resolve().parent.parent
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

from risk_dashboard.journal.db import init_journal_db
from risk_dashboard.kite_auth import ensure_kite
from risk_dashboard.journal.recon_detection import run_reconciliation_check


def main() -> None:
    init_journal_db()
    kite = ensure_kite()
    summary = run_reconciliation_check(kite)
    out = {
        "total_broker_positions": summary.total_broker_positions,
        "total_journal_positions": summary.total_journal_positions,
        "flags_open": summary.flags_open,
        "flags_resolved_this_run": summary.flags_resolved_this_run,
        "broker_missing_count": summary.broker_missing_count,
        "journal_missing_count": summary.journal_missing_count,
        "quantity_mismatch_count": summary.quantity_mismatch_count,
        "flags_created": summary.flags_created,
        "system_health": summary.system_health,
    }
    print(json.dumps(out, indent=2))
    if summary.system_health == "CRITICAL":
        sys.exit(2)
    if summary.system_health == "WARNING":
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
