#!/usr/bin/env python3
"""
Debug reconciliation for CRUDEOILM26MARFUT.
Run after opening Journal and seeing the open trade.
Usage: python scripts/debug_recon_crudeoil.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

repo_root = Path(__file__).resolve().parent.parent
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

from risk_dashboard.journal.db import init_journal_db, get_journal_connection
from risk_dashboard.journal.repository import JournalRepository
from risk_dashboard.journal.recon_detection import (
    load_broker_positions,
    load_journal_positions,
    compare_positions,
    _position_key,
    _mismatch_key,
    get_recon_flags,
)


def main():
    init_journal_db()
    kite = __import__("risk_dashboard.kite_auth", fromlist=["ensure_kite"]).ensure_kite()

    print("=" * 60)
    print("1) BROKER NET POSITIONS (normalized)")
    print("=" * 60)
    broker = load_broker_positions(kite)
    for k, v in sorted(broker.items()):
        if "CRUDEOIL" in k:
            print(f"  {k} -> qty={v.quantity} dir={v.direction}")
    print(f"  Total: {len(broker)} positions")
    crudeoil_broker_keys = [k for k in broker if "CRUDEOIL" in k]
    print(f"  CRUDEOIL keys in broker: {crudeoil_broker_keys}")

    print("\n" + "=" * 60)
    print("2) JOURNAL OPEN POSITIONS (aggregated)")
    print("=" * 60)
    journal, journal_ids = load_journal_positions(JournalRepository())
    for k, v in sorted(journal.items()):
        if "CRUDEOIL" in k:
            print(f"  {k} -> qty={v.quantity} dir={v.direction} trade_ids={journal_ids.get(k, [])}")
    print(f"  Total: {len(journal)} positions")
    crudeoil_journal_keys = [k for k in journal if "CRUDEOIL" in k]
    print(f"  CRUDEOIL keys in journal: {crudeoil_journal_keys}")

    print("\n" + "=" * 60)
    print("3) COMPARE KEYS FOR CRUDEOILM26MARFUT")
    print("=" * 60)
    # Guess exchange/product - MCX futures
    for ex in ("MCX", "NSE", "NFO"):
        for prod in ("NRML", "MIS", ""):
            k = _position_key(ex, "CRUDEOILM26MARFUT", prod)
            b = broker.get(k)
            j = journal.get(k)
            print(f"  key={k!r} broker={b} journal={j}")

    print("\n" + "=" * 60)
    print("4) MISMATCHES (from compare_positions)")
    print("=" * 60)
    mismatches = compare_positions(broker, journal, journal_ids)
    crudeoil_mismatches = [m for m in mismatches if "CRUDEOIL" in (m.get("tradingsymbol") or "")]
    for m in crudeoil_mismatches:
        print(f"  {_mismatch_key(m)}")
        print(f"    flag_type={m['flag_type']} broker_qty={m.get('broker_quantity')} journal_qty={m.get('journal_quantity')}")

    print("\n" + "=" * 60)
    print("5) reconciliation_flags for CRUDEOILM26MARFUT (OPEN)")
    print("=" * 60)
    with get_journal_connection() as conn:
        rows = conn.execute(
            """SELECT id, flag_type, status, exchange, tradingsymbol, product,
                      broker_quantity, journal_quantity, first_seen_at
               FROM reconciliation_flags
               WHERE tradingsymbol LIKE '%CRUDEOIL%' AND status = 'OPEN'
            """
        ).fetchall()
        for r in rows:
            print(f"  {dict(r)}")
        if not rows:
            print("  (no OPEN flags for CRUDEOIL)")

    print("\n" + "=" * 60)
    print("6) Run reconciliation check and re-query")
    print("=" * 60)
    from risk_dashboard.journal.recon_detection import run_reconciliation_check
    summary = run_reconciliation_check(kite, JournalRepository())
    print(f"  flags_open={summary.flags_open} health={summary.system_health}")
    with get_journal_connection() as conn:
        rows = conn.execute(
            """SELECT id, flag_type, status, exchange, tradingsymbol, product
               FROM reconciliation_flags WHERE tradingsymbol LIKE '%CRUDEOIL%' AND status = 'OPEN'
            """
        ).fetchall()
        for r in rows:
            print(f"  {dict(r)}")


if __name__ == "__main__":
    main()
