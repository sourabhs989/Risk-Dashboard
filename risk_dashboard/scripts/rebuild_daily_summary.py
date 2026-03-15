#!/usr/bin/env python3
"""
Rebuild daily_summary from journal.

  python -m risk_dashboard.scripts.rebuild_daily_summary
  python -m risk_dashboard.scripts.rebuild_daily_summary --wipe
  python -m risk_dashboard.scripts.rebuild_daily_summary --wipe --validate-from 2026-03-09 --validate-to 2026-03-14

--wipe  DELETE entire daily_summary then rebuild (fixes stubborn stale Mar 9/10 rows).
        Stop Streamlit first so the DB is not locked.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> None:
    from risk_dashboard.storage.daily_summary import (
        rebuild_daily_summary_from_journal_wipe_first,
        refresh_all_daily_summary,
        validate_daily_summary_vs_journal,
        _closed_trades_by_exit_date_ist,
    )

    p = argparse.ArgumentParser()
    p.add_argument(
        "--wipe",
        action="store_true",
        help="DELETE all daily_summary rows then full rebuild (recommended if debug still mismatches)",
    )
    p.add_argument("--validate-from", default=None)
    p.add_argument("--validate-to", default=None)
    p.add_argument("--print-by-d", default=None, help="YYYY-MM-DD print journal day sum from builder")
    args = p.parse_args()

    if args.print_by_d:
        by_d = _closed_trades_by_exit_date_ist()
        k = args.print_by_d[:10]
        xs = by_d.get(k, [])
        s = sum(float(x["realized_pnl"]) for x in xs)
        print(f"by_d[{k}] trades={len(xs)} sum_pnl={s:,.2f}")
        for x in xs:
            print(f"  {x['exit_time'][:32]} pnl={x['realized_pnl']}")
        return

    if args.wipe:
        print("Wiping daily_summary (DELETE ALL) …")
        n = rebuild_daily_summary_from_journal_wipe_first()
        print(f"Rebuilt {n} calendar day rows.")
    else:
        n = refresh_all_daily_summary()
        print(f"refresh_all_daily_summary: {n} calendar days upserted (no wipe).")
        print("If Mar 9/10 still wrong, run again with --wipe (stop Streamlit first).")

    if args.validate_from and args.validate_to:
        ok, errs = validate_daily_summary_vs_journal(args.validate_from, args.validate_to)
        if ok:
            print("validate_daily_summary_vs_journal: OK")
        else:
            print("validate_daily_summary_vs_journal: FAIL")
            for e in errs:
                print(" ", e)
            sys.exit(1)


if __name__ == "__main__":
    main()
