#!/usr/bin/env python3
"""
Verbose terminal debug: every CLOSED trade, IST vs UTC day, in-range checks,
per-day sums, daily_summary vs journal — script-only loggers.

Usage:
  cd <parent-of-risk_dashboard>
  python -m risk_dashboard.scripts.debug_equity_vs_journal --from 2025-03-01 --to 2025-03-31

Optional:
  --list-out-of-range   also print trades whose IST exit is OUTSIDE [from,to] (can be huge)
"""
from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def log(msg: str = "") -> None:
    print(msg, flush=True)


def main() -> None:
    from risk_dashboard.journal.db import get_journal_connection
    from risk_dashboard.journal.repository import JournalRepository, _row_to_trade
    from risk_dashboard.storage.deleted_positions import (
        build_position_key_from_trade_row,
        get_deleted_position_keys,
        is_position_key_deleted,
    )
    from risk_dashboard.storage.daily_summary import exit_date_ist, get_all_daily_summary_rows

    p = argparse.ArgumentParser()
    p.add_argument("--from", dest="date_from", required=True)
    p.add_argument("--to", dest="date_to", required=True)
    p.add_argument("--list-out-of-range", action="store_true")
    args = p.parse_args()
    d0, d1 = args.date_from[:10], args.date_to[:10]

    log("=" * 100)
    log("DEBUG: EQUITY vs JOURNAL — full trade audit (terminal only)")
    log("=" * 100)
    log(f"RANGE (inclusive on IST exit day):  {d0}  ..  {d1}")
    log("")

    # ------------------------------------------------------------------
    # A) Raw DB: every CLOSED trade with exit_time
    # ------------------------------------------------------------------
    log("[A] RAW JOURNAL DB — SELECT all CLOSED + exit_time NOT NULL")
    # SELECT * so sqlite3.Row has every column _row_to_trade() expects (product, etc.)
    with get_journal_connection() as conn:
        raw_rows = conn.execute(
            """
            SELECT *
            FROM trades
            WHERE status = 'CLOSED' AND exit_time IS NOT NULL
            ORDER BY exit_time ASC, id ASC
            """
        ).fetchall()
    log(f"    total CLOSED rows in DB: {len(raw_rows)}")
    deleted_keys_hist = get_deleted_position_keys()
    # IST exit-day coverage: why "nothing after March 10"?
    ist_days: list[str] = []
    for r in raw_rows:
        t = _row_to_trade(r)
        if deleted_keys_hist and is_position_key_deleted(
            build_position_key_from_trade_row(t), deleted_keys_hist
        ):
            continue
        ed = exit_date_ist(t.exit_time) or ""
        if ed:
            ist_days.append(ed)
    if ist_days:
        log(f"    earliest IST exit day in DB (non-deleted): {min(ist_days)}")
        log(f"    latest IST exit day in DB (non-deleted):   {max(ist_days)}")
        by_day = defaultdict(int)
        for d in ist_days:
            by_day[d] += 1
        in_window = [d for d in sorted(by_day.keys()) if d0 <= d <= d1]
        log(f"    IST exit days that fall INSIDE your [{d0}..{d1}] window: {len(in_window)} distinct days")
        if in_window:
            log(f"      those days: {in_window}")
        missing_in_window = []
        # optional: enumerate calendar days in range with zero closes
        from datetime import date as dt_date, timedelta

        try:
            a, b = dt_date.fromisoformat(d0), dt_date.fromisoformat(d1)
            cur = a
            while cur <= b:
                ds = cur.isoformat()
                if ds not in by_day:
                    missing_in_window.append(ds)
                cur += timedelta(days=1)
            if missing_in_window:
                log(
                    f"    calendar days in range with ZERO CLOSED exits (IST): {missing_in_window}"
                )
                log(
                    "      => No trade appears on those days because nothing CLOSED that day in the journal."
                )
        except Exception:
            pass
        # next close after range end
        after = [d for d in sorted(by_day.keys()) if d > d1]
        if after:
            log(f"    next IST exit day AFTER your window: {after[0]} ({by_day[after[0]]} trades)")
    log("")
    if ist_days and d0[:4] != max(ist_days)[:4]:
        log(
            f"    *** YEAR CHECK: your --from/--to use year {d0[:4]}; "
            f"most recent data in DB is year {max(ist_days)[:4]}. "
            f"Use --from {max(ist_days)[:7]}-09 if you meant that March. ***"
        )
        log("")

    deleted_keys = deleted_keys_hist
    log(f"[B] Deleted-position filter: {len(deleted_keys)} keys in store (trades excluded same as UI repo)")
    log("")

    trades_in_range_ist: list = []  # included in Journal PnL for [d0,d1]
    trades_excluded_deleted: list = []
    trades_utc_in_range_ist_out: list = []  # UTC calendar in range but IST day outside
    trades_ist_in_range: list = []

    for r in raw_rows:
        t = _row_to_trade(r)
        ex = (t.exit_time or "")[:50]
        utc_day = ex[:10] if len(ex) >= 10 else ""
        ed_ist = exit_date_ist(t.exit_time) or ""
        pnl = float(t.realized_pnl or 0)
        if deleted_keys:
            pk = build_position_key_from_trade_row(t)
            if is_position_key_deleted(pk, deleted_keys):
                trades_excluded_deleted.append(
                    (t.id, t.tradingsymbol, ex, utc_day, ed_ist, pnl, "DELETED_FILTER")
                )
                continue

        in_ist = bool(ed_ist and d0 <= ed_ist <= d1)
        utc_in = bool(utc_day and d0 <= utc_day <= d1)

        if in_ist:
            trades_ist_in_range.append((t.id, t.exchange, t.tradingsymbol, ex, utc_day, ed_ist, pnl))
        if utc_in and not in_ist and ed_ist:
            trades_utc_in_range_ist_out.append((t.id, t.tradingsymbol, ex, utc_day, ed_ist, pnl))

    log("[C] TRADES INCLUDED IN JOURNAL PnL FOR RANGE (IST exit day in [from,to], not deleted)")
    log(
        "    id      exchange  symbol           exit_time (raw)                  UTC_day    IST_day    realized_pnl   run_sum"
    )
    log("    " + "-" * 96)
    run = 0.0
    for tid, ex, sym, raw_ex, utc_d, ist_d, pnl in trades_ist_in_range:
        run += pnl
        log(
            f"    {str(tid):<7} {str(ex)[:8]:<8} {str(sym)[:16]:<16} {raw_ex[:32]:<32} {utc_d}  {ist_d}  {pnl:>14,.2f}  {run:>14,.2f}"
        )
    log("    " + "-" * 96)
    log(f"    COUNT (included)     = {len(trades_ist_in_range)}")
    log(f"    SUM realized_pnl   = {run:,.2f}   <-- Journal total for this range (raw DB − deleted, IST filter)")
    log("")

    if trades_excluded_deleted:
        log(f"[D] EXCLUDED (deleted position keys): {len(trades_excluded_deleted)} trades")
        for tid, sym, ex, utc_d, ed_ist, pnl, _ in trades_excluded_deleted[:30]:
            log(f"    id={tid} {sym} ed_ist={ed_ist} pnl={pnl:,.2f} exit={ex[:28]}")
        if len(trades_excluded_deleted) > 30:
            log(f"    ... +{len(trades_excluded_deleted) - 30} more")
        log("")

    if trades_utc_in_range_ist_out:
        log(
            f"[E] UTC calendar day in [{d0},{d1}] but IST exit day OUTSIDE range "
            f"(would mismatch old substr(exit_time,1,10) vs IST): {len(trades_utc_in_range_ist_out)}"
        )
        for tid, sym, ex, utc_d, ed_ist, pnl in trades_utc_in_range_ist_out[:25]:
            log(f"    id={tid} {sym} UTC={utc_d} IST={ed_ist} pnl={pnl:,.2f}")
        if len(trades_utc_in_range_ist_out) > 25:
            log(f"    ... +{len(trades_utc_in_range_ist_out) - 25} more")
        log("")

    # ------------------------------------------------------------------
    # F) Per IST day aggregation (same as daily_summary build)
    # ------------------------------------------------------------------
    by_ist: dict[str, list] = defaultdict(list)
    for tid, ex, sym, raw_ex, utc_d, ist_d, pnl in trades_ist_in_range:
        by_ist[ist_d].append((tid, sym, pnl))
    log("[F] PER-DAY (IST) — trades rolled into that day + day sum")
    for day in sorted(by_ist.keys()):
        rows = by_ist[day]
        day_sum = sum(x[2] for x in rows)
        log(f"    --- {day}  ({len(rows)} trades)  day_sum = {day_sum:,.2f}")
        for tid, sym, pnl in rows:
            log(f"         id={tid}  {sym[:20]:<20}  pnl={pnl:,.2f}")
    log("")

    # ------------------------------------------------------------------
    # G) daily_summary rows in same range
    # ------------------------------------------------------------------
    all_ds = get_all_daily_summary_rows()
    ds_in_range = [
        r for r in all_ds if r.get("date") and d0 <= (r["date"])[:10] <= d1
    ]
    log("[G] daily_summary rows in range (what Equity curve sums)")
    log("    date         realized_pnl   (running sum over days)")
    run_ds = 0.0
    for r in sorted(ds_in_range, key=lambda x: x["date"]):
        k = r["date"][:10]
        v = float(r.get("realized_pnl") or 0)
        run_ds += v
        log(f"    {k}   {v:>14,.2f}   run_sum={run_ds:,.2f}")
    log(f"    days={len(ds_in_range)}   TOTAL daily_summary Σ in range = {run_ds:,.2f}")
    log("")

    # ------------------------------------------------------------------
    # H) Day-by-day journal vs daily_summary
    # ------------------------------------------------------------------
    log("[H] RECONCILE by IST day: journal_day_sum vs daily_summary.realized_pnl")
    ds_map = {(r["date"])[:10]: float(r.get("realized_pnl") or 0) for r in ds_in_range}
    all_days = sorted(set(by_ist.keys()) | set(ds_map.keys()))
    for day in all_days:
        jsum = sum(x[2] for x in by_ist.get(day, []))
        dsv = ds_map.get(day)
        if dsv is None:
            log(f"    {day}  journal={jsum:,.2f}  daily_summary=MISSING")
        elif abs(jsum - dsv) > 0.02:
            log(f"    {day}  journal={jsum:,.2f}  daily_summary={dsv:,.2f}  DIFF={jsum - dsv:,.2f}")
        else:
            log(f"    {day}  OK  {jsum:,.2f}")
    log("")

    # ------------------------------------------------------------------
    # I) Repository get_trades (same as UI) — should match [C] sum
    # ------------------------------------------------------------------
    repo = JournalRepository()
    closed_ui = repo.get_trades(from_date=d0, to_date=d1, status="CLOSED", limit=200_000)
    ui_sum = sum(float(t.realized_pnl or 0) for t in closed_ui)
    log("[I] Repository.get_trades(CLOSED, from, to) — same filter as Journal tab")
    log(f"    count = {len(closed_ui)}   sum = {ui_sum:,.2f}")
    log(f"    raw script sum [C] = {run:,.2f}   match = {abs(ui_sum - run) < 1.0}")
    log("")

    # ------------------------------------------------------------------
    # J) Final comparison
    # ------------------------------------------------------------------
    log("[J] TOTALS")
    log(f"    Journal (IST in range, not deleted)     Σ PnL = {run:,.2f}")
    log(f"    daily_summary (rows in range)           Σ PnL = {run_ds:,.2f}")
    log(f"    DELTA (journal - daily_summary)         = {run - run_ds:,.2f}")
    if abs(run - run_ds) < 1.0:
        log("    => Match.")
    else:
        log("    => MISMATCH — refresh daily_summary from Journal; see [H] for which days differ.")
    log("=" * 100)

    if args.list_out_of_range:
        log("[OPTIONAL] CLOSED trades with IST outside range (first 100)")
        c = 0
        for r in raw_rows:
            t = _row_to_trade(r)
            if deleted_keys:
                if is_position_key_deleted(build_position_key_from_trade_row(t), deleted_keys):
                    continue
            ed = exit_date_ist(t.exit_time) or ""
            if ed and (ed < d0 or ed > d1):
                log(
                    f"    id={t.id} IST={ed} pnl={float(t.realized_pnl or 0):,.2f} "
                    f"exit={str(t.exit_time)[:30]}"
                )
                c += 1
                if c >= 100:
                    break


if __name__ == "__main__":
    main()
