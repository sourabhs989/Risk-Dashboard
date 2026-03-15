#!/usr/bin/env python3
"""
Debug why trades don't show on the dashboard.
Run from project root: python scripts/debug_journal_trades.py

Prints: DB path, raw trade count, sample entry_time values, date range in DB,
        and what get_trades(get_trades_by_date_for_display) return for different months.
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main():
    from risk_dashboard.journal.settings import JOURNAL_DB_PATH
    from risk_dashboard.journal.db import init_journal_db
    from risk_dashboard.journal.repository import JournalRepository

    print("=== 1. DB path (must be same when Streamlit runs) ===")
    print(JOURNAL_DB_PATH)
    print("Exists:", JOURNAL_DB_PATH.exists())

    if not JOURNAL_DB_PATH.exists():
        print("DB file not found. Run import first.")
        sys.exit(1)

    init_journal_db()
    repo = JournalRepository()

    print("\n=== 2. Raw trades table (first 10 rows) ===")
    conn = sqlite3.connect(str(JOURNAL_DB_PATH))
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT id, entry_time, exit_time, tradingsymbol, direction, status FROM trades LIMIT 10").fetchall()
    for r in rows:
        print(dict(r))
    if not rows:
        print("(no rows)")

    print("\n=== 3. entry_time format (first 10 chars = date part for filter) ===")
    for r in rows[:3]:
        et = r["entry_time"] or ""
        print(f"  entry_time={repr(et)}  substr(1,10)={repr(et[:10]) if et else 'N/A'}")

    print("\n=== 4. Distinct date prefixes in trades (substr(entry_time,1,10)) ===")
    dates = conn.execute(
        "SELECT DISTINCT substr(entry_time, 1, 10) AS d FROM trades WHERE entry_time IS NOT NULL ORDER BY d"
    ).fetchall()
    for (d,) in dates:
        print(f"  {d}")
    if not dates:
        print("  (none)")

    print("\n=== 5. Count by month (what UI filter would see) ===")
    seen = set()
    for (d,) in (dates or []):
        ym = d[:7]  # YYYY-MM
        if ym in seen:
            continue
        seen.add(ym)
        from_d = ym + "-01"
        to_d = ym + "-31"  # approximate; repo uses calendar.monthrange
        c = conn.execute(
            "SELECT COUNT(*) FROM trades WHERE substr(entry_time, 1, 10) >= ? AND substr(entry_time, 1, 10) <= ?",
            (from_d, to_d),
        ).fetchone()[0]
        print(f"  {ym}: {c} trades")

    conn.close()

    print("\n=== 6. Repository get_trades (no date filter) ===")
    all_trades = repo.get_trades(limit=5000)
    print(f"  get_trades(limit=5000): {len(all_trades)} trades")

    if all_trades:
        t = all_trades[0]
        print(f"  First: {t.entry_time} {t.tradingsymbol} {t.direction}")

    print("\n=== 7. Repository get_trades_by_date_for_display for a few months ===")
    # If we have any trade, get its date and try that month
    if all_trades:
        sample_date = all_trades[0].entry_time[:10]  # YYYY-MM-DD
        year_month = sample_date[:7]  # YYYY-MM
        from_date = year_month + "-01"
        if len(sample_date) >= 10:
            y, m = int(sample_date[:4]), int(sample_date[5:7])
            import calendar
            last = calendar.monthrange(y, m)[1]
            to_date = f"{y}-{m:02d}-{last}"
        else:
            to_date = from_date
        by_date = repo.get_trades_by_date_for_display(from_date=from_date, to_date=to_date)
        print(f"  For {year_month} (from_date={from_date}, to_date={to_date}): {len(by_date)} date groups")
        for d, rows in by_date[:3]:
            print(f"    {d}: {len(rows)} rows")
    else:
        print("  No trades in DB, so no month to try.")

    print("\n=== 8. If Streamlit shows nothing: check that the month dropdown includes the month printed in (4). ===")


if __name__ == "__main__":
    main()
