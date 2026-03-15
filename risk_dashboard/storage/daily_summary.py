"""
P1B: daily_summary — daily realized analytics fact (IST exit date).

Grain: one row per calendar date = IST exit date of CLOSED trades.
R(c): sticky capital_base_rupees_c, risk_per_trade_pct_c, risk_per_trade_rupees_c;
      realized_r_c / avg_r_c use that row’s denom only. realized_R / avg_R kept for UI compat.
computed_at_utc on each refresh. daily_snapshots_v2 is operational only — not this table.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from risk_dashboard.storage.store import DB_PATH

try:
    from zoneinfo import ZoneInfo
    IST = ZoneInfo("Asia/Kolkata")
except ImportError:
    IST = timezone(timedelta(hours=5, minutes=30))


def _today_ist() -> date:
    return datetime.now(IST).date()


def exit_date_ist(exit_time: Optional[str]) -> Optional[str]:
    """Calendar date in Asia/Kolkata for exit_time. Naive timestamps assumed IST."""
    if not exit_time or len(exit_time) < 10:
        return None
    try:
        ts = exit_time.replace("Z", "+00:00")
        dt = datetime.fromisoformat(ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=IST)
        else:
            dt = dt.astimezone(IST)
        return dt.date().isoformat()
    except Exception:
        return exit_time[:10]


@contextmanager
def _get_connection():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _columns(conn: sqlite3.Connection, table: str) -> Set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS daily_summary (
            date TEXT PRIMARY KEY,
            realized_pnl REAL NOT NULL,
            realized_R REAL NOT NULL,
            trades_closed INTEGER NOT NULL,
            wins INTEGER NOT NULL,
            losses INTEGER NOT NULL,
            max_consecutive_losses INTEGER NOT NULL,
            avg_R REAL,
            open_risk_eod REAL,
            open_risk_R_eod REAL,
            positions_without_sl_eod INTEGER,
            margin_utilized_eod REAL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    cols = _columns(conn, "daily_summary")
    alters = [
        ("flat_trades_count", "INTEGER NOT NULL DEFAULT 0"),
        ("risk_per_trade_rupees_c", "REAL"),
        ("realized_r_c", "REAL"),
        ("avg_r_c", "REAL"),
        ("computed_at_utc", "TEXT"),
        ("gross_profit", "REAL"),
        ("gross_loss", "REAL"),
        ("capital_base_rupees_c", "REAL"),
        ("risk_per_trade_pct_c", "REAL"),
    ]
    for name, decl in alters:
        if name not in cols:
            conn.execute(f"ALTER TABLE daily_summary ADD COLUMN {name} {decl}")


@dataclass
class EODSnapshot:
    open_risk_eod: Optional[float] = None
    open_risk_R_eod: Optional[float] = None
    positions_without_sl_eod: Optional[int] = None
    margin_utilized_eod: Optional[float] = None


def _closed_trades_by_exit_date_ist() -> Dict[str, List[Dict[str, Any]]]:
    """
    Journal CLOSED trades grouped by IST exit calendar date.

    CONTRACT (must match Journal / repository.get_trades CLOSED):
    - status CLOSED, exit_time NOT NULL
    - exclude deleted-position keys (same as exposure + Journal analytics)
    """
    from risk_dashboard.journal.db import get_journal_connection
    from risk_dashboard.storage.deleted_positions import (
        build_position_key_from_trade_row,
        get_deleted_position_keys,
        is_position_key_deleted,
    )

    # Lazy import so keys match Journal exactly (dict(r) can differ from TradeRow for keys).
    from risk_dashboard.journal.repository import _row_to_trade

    deleted = get_deleted_position_keys()
    out: Dict[str, List[Dict[str, Any]]] = {}
    with get_journal_connection() as jconn:
        rows = jconn.execute(
            """
            SELECT * FROM trades
            WHERE status = 'CLOSED' AND exit_time IS NOT NULL
            """
        ).fetchall()
    for r in rows:
        t = _row_to_trade(r)
        if deleted and is_position_key_deleted(build_position_key_from_trade_row(t), deleted):
            continue
        ed = exit_date_ist(t.exit_time)
        if not ed:
            continue
        out.setdefault(ed, []).append(
            {"exit_time": t.exit_time, "realized_pnl": t.realized_pnl or 0.0}
        )
    for ed in out:
        out[ed].sort(key=lambda x: x["exit_time"])
    return out


def compute_daily_summary(
    target_date: str,
    risk_per_trade_rupees_c: float,
    eod_snapshot: Optional[EODSnapshot] = None,
    closed_on_date: Optional[List[Dict[str, Any]]] = None,
    capital_base_rupees_c: Optional[float] = None,
    risk_per_trade_pct_c: Optional[float] = None,
) -> Dict[str, Any]:
    """
    target_date = YYYY-MM-DD (IST). CLOSED trades whose IST exit date equals target_date.
    risk_per_trade_rupees_c = sticky 1R for that day row (already persisted or new current).
    """
    if closed_on_date is None:
        by_d = _closed_trades_by_exit_date_ist()
        closed = by_d.get(target_date[:10], [])
    else:
        closed = closed_on_date

    realized_pnl = 0.0
    wins = losses = flats = 0
    gross_profit = 0.0
    gross_loss = 0.0
    per_r_c: List[float] = []

    for t in closed:
        pnl = float(t.get("realized_pnl") or 0.0)
        realized_pnl += pnl
        if pnl > 0:
            wins += 1
            gross_profit += pnl
        elif pnl < 0:
            losses += 1
            gross_loss += abs(pnl)
        else:
            flats += 1
        if risk_per_trade_rupees_c > 0:
            per_r_c.append(pnl / risk_per_trade_rupees_c)

    realized_r_c = (realized_pnl / risk_per_trade_rupees_c) if risk_per_trade_rupees_c > 0 else 0.0
    avg_r_c = (sum(per_r_c) / len(per_r_c)) if per_r_c else None

    max_streak = streak = 0
    for t in closed:
        pnl = float(t.get("realized_pnl") or 0.0)
        if pnl <= 0:
            streak += 1
            max_streak = max(max_streak, streak)
        else:
            streak = 0

    now_local = datetime.now(timezone.utc).isoformat()
    from risk_dashboard.analytics_settings import (
        get_effective_capital_base_rupees,
        get_effective_risk_per_trade_pct,
    )

    cap = capital_base_rupees_c if capital_base_rupees_c and capital_base_rupees_c > 0 else get_effective_capital_base_rupees()
    pct = risk_per_trade_pct_c if risk_per_trade_pct_c and risk_per_trade_pct_c > 0 else get_effective_risk_per_trade_pct()
    row = {
        "date": target_date[:10],
        "realized_pnl": realized_pnl,
        "realized_R": realized_r_c,
        "realized_r_c": realized_r_c,
        "trades_closed": len(closed),
        "wins": wins,
        "losses": losses,
        "flat_trades_count": flats,
        "max_consecutive_losses": max_streak,
        "avg_R": avg_r_c,
        "avg_r_c": avg_r_c,
        "capital_base_rupees_c": cap,
        "risk_per_trade_pct_c": pct,
        "risk_per_trade_rupees_c": risk_per_trade_rupees_c,
        "open_risk_eod": None,
        "open_risk_R_eod": None,
        "positions_without_sl_eod": None,
        "margin_utilized_eod": None,
        "gross_profit": gross_profit if gross_profit else None,
        "gross_loss": gross_loss if gross_loss else None,
        "created_at": now_local,
        "updated_at": now_local,
        "computed_at_utc": now_local,
    }
    if eod_snapshot:
        row["open_risk_eod"] = eod_snapshot.open_risk_eod
        row["open_risk_R_eod"] = eod_snapshot.open_risk_R_eod
        row["positions_without_sl_eod"] = eod_snapshot.positions_without_sl_eod
        row["margin_utilized_eod"] = eod_snapshot.margin_utilized_eod
    return row


def upsert_daily_summary(record: Dict[str, Any]) -> None:
    """Sticky R(c): on conflict, keep existing capital_base / pct / risk_rupees when already set."""
    with _get_connection() as conn:
        _ensure_table(conn)
        conn.execute(
            """
            INSERT INTO daily_summary (
                date, realized_pnl, realized_R, trades_closed, wins, losses,
                max_consecutive_losses, avg_R, open_risk_eod, open_risk_R_eod,
                positions_without_sl_eod, margin_utilized_eod, created_at, updated_at,
                flat_trades_count, risk_per_trade_rupees_c, realized_r_c, avg_r_c,
                computed_at_utc, gross_profit, gross_loss,
                capital_base_rupees_c, risk_per_trade_pct_c
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(date) DO UPDATE SET
                realized_pnl = excluded.realized_pnl,
                trades_closed = excluded.trades_closed,
                wins = excluded.wins,
                losses = excluded.losses,
                flat_trades_count = excluded.flat_trades_count,
                max_consecutive_losses = excluded.max_consecutive_losses,
                gross_profit = excluded.gross_profit,
                gross_loss = excluded.gross_loss,
                computed_at_utc = excluded.computed_at_utc,
                open_risk_eod = COALESCE(excluded.open_risk_eod, daily_summary.open_risk_eod),
                open_risk_R_eod = COALESCE(excluded.open_risk_R_eod, daily_summary.open_risk_R_eod),
                positions_without_sl_eod = COALESCE(excluded.positions_without_sl_eod, daily_summary.positions_without_sl_eod),
                margin_utilized_eod = COALESCE(excluded.margin_utilized_eod, daily_summary.margin_utilized_eod),
                updated_at = excluded.updated_at,
                capital_base_rupees_c = CASE
                  WHEN daily_summary.risk_per_trade_rupees_c IS NOT NULL AND daily_summary.risk_per_trade_rupees_c > 0
                  THEN daily_summary.capital_base_rupees_c ELSE excluded.capital_base_rupees_c END,
                risk_per_trade_pct_c = CASE
                  WHEN daily_summary.risk_per_trade_rupees_c IS NOT NULL AND daily_summary.risk_per_trade_rupees_c > 0
                  THEN daily_summary.risk_per_trade_pct_c ELSE excluded.risk_per_trade_pct_c END,
                risk_per_trade_rupees_c = CASE
                  WHEN daily_summary.risk_per_trade_rupees_c IS NOT NULL AND daily_summary.risk_per_trade_rupees_c > 0
                  THEN daily_summary.risk_per_trade_rupees_c ELSE excluded.risk_per_trade_rupees_c END,
                realized_R = CASE WHEN (CASE
                  WHEN daily_summary.risk_per_trade_rupees_c IS NOT NULL AND daily_summary.risk_per_trade_rupees_c > 0
                  THEN daily_summary.risk_per_trade_rupees_c ELSE NULLIF(excluded.risk_per_trade_rupees_c,0) END) > 0
                  THEN excluded.realized_pnl / (CASE
                  WHEN daily_summary.risk_per_trade_rupees_c IS NOT NULL AND daily_summary.risk_per_trade_rupees_c > 0
                  THEN daily_summary.risk_per_trade_rupees_c ELSE excluded.risk_per_trade_rupees_c END) ELSE 0 END,
                realized_r_c = CASE WHEN (CASE
                  WHEN daily_summary.risk_per_trade_rupees_c IS NOT NULL AND daily_summary.risk_per_trade_rupees_c > 0
                  THEN daily_summary.risk_per_trade_rupees_c ELSE NULLIF(excluded.risk_per_trade_rupees_c,0) END) > 0
                  THEN excluded.realized_pnl / (CASE
                  WHEN daily_summary.risk_per_trade_rupees_c IS NOT NULL AND daily_summary.risk_per_trade_rupees_c > 0
                  THEN daily_summary.risk_per_trade_rupees_c ELSE excluded.risk_per_trade_rupees_c END) ELSE 0 END,
                avg_R = excluded.avg_r_c,
                avg_r_c = excluded.avg_r_c
            """,
            (
                record["date"],
                record["realized_pnl"],
                record.get("realized_r_c", record.get("realized_R", 0)),
                record["trades_closed"],
                record["wins"],
                record["losses"],
                record["max_consecutive_losses"],
                record.get("avg_r_c", record.get("avg_R")),
                record.get("open_risk_eod"),
                record.get("open_risk_R_eod"),
                record.get("positions_without_sl_eod"),
                record.get("margin_utilized_eod"),
                record["created_at"],
                record["updated_at"],
                record.get("flat_trades_count", 0),
                record.get("risk_per_trade_rupees_c"),
                record.get("realized_r_c", record.get("realized_R", 0)),
                record.get("avg_r_c", record.get("avg_R")),
                record.get("computed_at_utc", record["updated_at"]),
                record.get("gross_profit"),
                record.get("gross_loss"),
                record.get("capital_base_rupees_c"),
                record.get("risk_per_trade_pct_c"),
            ),
        )


def get_daily_summary(target_date: str) -> Optional[Dict[str, Any]]:
    with _get_connection() as conn:
        _ensure_table(conn)
        row = conn.execute(
            "SELECT * FROM daily_summary WHERE date = ?",
            (target_date,),
        ).fetchone()
    if not row:
        return None
    return dict(row)


def _sticky_daily_denom(date_str: str) -> Tuple[float, float, float]:
    """(capital_base, pct, risk_rupees_c) for date row — existing sticky or current."""
    from risk_dashboard.analytics_settings import (
        get_effective_capital_base_rupees,
        get_effective_risk_per_trade_pct,
    )

    ex = get_daily_summary(date_str[:10])
    if ex and ex.get("risk_per_trade_rupees_c") and float(ex["risk_per_trade_rupees_c"]) > 0:
        r = float(ex["risk_per_trade_rupees_c"])
        cap = ex.get("capital_base_rupees_c")
        pct = ex.get("risk_per_trade_pct_c")
        if cap is None or float(cap) <= 0:
            cap = get_effective_capital_base_rupees()
        if pct is None or float(pct) <= 0:
            pct = get_effective_risk_per_trade_pct()
        return float(cap), float(pct), r
    cap = get_effective_capital_base_rupees()
    pct = get_effective_risk_per_trade_pct()
    return cap, pct, cap * pct / 100.0


def refresh_daily_summary_for_date(date_ist: str, risk_per_trade_rupees_c: Optional[float] = None) -> Dict[str, Any]:
    by_d = _closed_trades_by_exit_date_ist()
    if risk_per_trade_rupees_c is not None and risk_per_trade_rupees_c > 0:
        from risk_dashboard.analytics_settings import (
            get_effective_capital_base_rupees,
            get_effective_risk_per_trade_pct,
        )
        cap, pct = get_effective_capital_base_rupees(), get_effective_risk_per_trade_pct()
        r = risk_per_trade_rupees_c
    else:
        cap, pct, r = _sticky_daily_denom(date_ist)
    rec = compute_daily_summary(
        date_ist,
        r,
        eod_snapshot=None,
        closed_on_date=by_d.get(date_ist[:10], []),
        capital_base_rupees_c=cap,
        risk_per_trade_pct_c=pct,
    )
    upsert_daily_summary(rec)
    return rec


def refresh_daily_summary_range(start_date: str, end_date: str, risk_per_trade_rupees_c: Optional[float] = None) -> int:
    by_d = _closed_trades_by_exit_date_ist()
    d0 = date.fromisoformat(start_date[:10])
    d1 = date.fromisoformat(end_date[:10])
    n = 0
    cur = d0
    while cur <= d1:
        ds = cur.isoformat()
        if risk_per_trade_rupees_c is not None and risk_per_trade_rupees_c > 0:
            from risk_dashboard.analytics_settings import (
                get_effective_capital_base_rupees,
                get_effective_risk_per_trade_pct,
            )
            cap, pct = get_effective_capital_base_rupees(), get_effective_risk_per_trade_pct()
            r = risk_per_trade_rupees_c
        else:
            cap, pct, r = _sticky_daily_denom(ds)
        rec = compute_daily_summary(
            ds, r, closed_on_date=by_d.get(ds, []),
            capital_base_rupees_c=cap, risk_per_trade_pct_c=pct,
        )
        upsert_daily_summary(rec)
        n += 1
        cur += timedelta(days=1)
    return n


def refresh_all_daily_summary(risk_per_trade_rupees_c: Optional[float] = None) -> int:
    by_d = _closed_trades_by_exit_date_ist()
    if not by_d:
        return 0
    dates = sorted(by_d.keys())
    return refresh_daily_summary_range(dates[0], dates[-1], risk_per_trade_rupees_c)


def wipe_daily_summary_table() -> None:
    """DELETE ALL rows. Next refresh_all repopulates from journal only."""
    with _get_connection() as conn:
        _ensure_table(conn)
        conn.execute("DELETE FROM daily_summary")


def rebuild_daily_summary_from_journal_wipe_first() -> int:
    """
    Nuclear: empty daily_summary then full rebuild. Use when upserts left stale rows
    or after inclusion-rule changes. Closes any app using the DB first recommended.
    """
    wipe_daily_summary_table()
    return refresh_all_daily_summary()


def validate_daily_summary_vs_journal(
    date_from: str, date_to: str, tol: float = 1.0
) -> Tuple[bool, List[str]]:
    """
    For each IST day in [date_from, date_to], journal sum (same trade set as daily_summary)
    must equal daily_summary.realized_pnl. Returns (ok, list of error lines).
    """
    by_d = _closed_trades_by_exit_date_ist()
    errs: List[str] = []
    d0, d1 = date_from[:10], date_to[:10]
    cur = date.fromisoformat(d0)
    end = date.fromisoformat(d1)
    while cur <= end:
        ds = cur.isoformat()
        jsum = sum(float(x["realized_pnl"]) for x in by_d.get(ds, []))
        row = get_daily_summary(ds)
        dsv = float(row["realized_pnl"]) if row else None
        if dsv is None and abs(jsum) > tol:
            errs.append(f"{ds} journal={jsum:,.2f} daily_summary=MISSING")
        elif dsv is not None and abs(jsum - dsv) > tol:
            errs.append(f"{ds} journal={jsum:,.2f} daily_summary={dsv:,.2f} diff={jsum - dsv:,.2f}")
        cur += timedelta(days=1)
    return (len(errs) == 0, errs)


def ensure_previous_day_snapshot(risk_per_trade_amount: float) -> None:
    """Backward compat: fill yesterday if missing (uses passed risk as R(c) denom)."""
    yesterday = _today_ist() - timedelta(days=1)
    yesterday_str = yesterday.isoformat()
    if get_daily_summary(yesterday_str) is not None:
        return
    refresh_daily_summary_for_date(yesterday_str, risk_per_trade_amount)


def snapshot_daily_summary(
    target_date: str,
    risk_per_trade_amount: float,
    eod_snapshot: Optional[EODSnapshot] = None,
) -> Dict[str, Any]:
    from risk_dashboard.analytics_settings import (
        get_effective_capital_base_rupees,
        get_effective_risk_per_trade_pct,
    )
    cap, pct = get_effective_capital_base_rupees(), get_effective_risk_per_trade_pct()
    rec = compute_daily_summary(
        target_date,
        risk_per_trade_amount,
        eod_snapshot=eod_snapshot,
        capital_base_rupees_c=cap,
        risk_per_trade_pct_c=pct,
    )
    upsert_daily_summary(rec)
    return rec


# --- P1B daily metrics (from fact table in app DB daily_summary) ---
def get_all_daily_summary_rows() -> List[Dict[str, Any]]:
    """Ordered by date ASC for charts (daily_summary only)."""
    import time as _time
    from risk_dashboard.ui.v2.perf_instrumentation import record_query

    _t0 = _time.perf_counter()
    with _get_connection() as conn:
        _ensure_table(conn)
        rows = conn.execute(
            """
            SELECT date, realized_pnl, realized_r_c, risk_per_trade_rupees_c,
                   trades_closed, wins, losses, capital_base_rupees_c, risk_per_trade_pct_c
            FROM daily_summary ORDER BY date ASC
            """
        ).fetchall()
    out = [dict(r) for r in rows]
    record_query("daily_summary.get_all_daily_summary_rows", (_time.perf_counter() - _t0) * 1000, len(out))
    return out


def get_daily_summary_rows_range(
    date_from: str, date_to: str
) -> List[Dict[str, Any]]:
    """
    daily_summary rows with date in [date_from, date_to] inclusive (YYYY-MM-DD).
    IST calendar day as stored. Ordered ASC. No zero-fill for missing days.
    """
    import time as _time
    from risk_dashboard.ui.v2.perf_instrumentation import record_query

    fd, td = date_from[:10], date_to[:10]
    _t0 = _time.perf_counter()
    with _get_connection() as conn:
        _ensure_table(conn)
        rows = conn.execute(
            """
            SELECT date, realized_pnl, realized_r_c, risk_per_trade_rupees_c,
                   trades_closed, wins, losses, capital_base_rupees_c, risk_per_trade_pct_c
            FROM daily_summary
            WHERE date >= ? AND date <= ?
            ORDER BY date ASC
            """,
            (fd, td),
        ).fetchall()
    out = [dict(r) for r in rows]
    record_query("daily_summary.get_daily_summary_rows_range", (_time.perf_counter() - _t0) * 1000, len(out))
    return out


def daily_metrics_from_summary() -> Dict[str, Any]:
    """Best/worst day, cumulative PnL, drawdown on cumulative daily realized (ordered by date)."""
    import time as _time
    from risk_dashboard.ui.v2.perf_instrumentation import record_query

    _t0 = _time.perf_counter()
    with _get_connection() as conn:
        _ensure_table(conn)
        rows = conn.execute(
            "SELECT date, realized_pnl, realized_r_c, risk_per_trade_rupees_c FROM daily_summary ORDER BY date ASC"
        ).fetchall()
    record_query("daily_summary.daily_metrics_from_summary", (_time.perf_counter() - _t0) * 1000, len(rows))
    if not rows:
        return {
            "best_day_pnl": None,
            "worst_day_pnl": None,
            "cumulative_pnl": 0.0,
            "max_drawdown_pnl": 0.0,
            "days_count": 0,
        }
    pnls = [float(r["realized_pnl"]) for r in rows]
    cum = 0.0
    peak = 0.0
    max_dd = 0.0
    for p in pnls:
        cum += p
        peak = max(peak, cum)
        max_dd = max(max_dd, peak - cum)
    return {
        "best_day_pnl": max(pnls),
        "worst_day_pnl": min(pnls),
        "cumulative_pnl": cum,
        "max_drawdown_pnl": max_dd,
        "days_count": len(rows),
    }


def daily_metrics_from_rows(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Same semantics as daily_metrics_from_summary() but without a second DB read.
    rows: ordered by date ASC; need realized_pnl (and optionally realized_r_c unused here).
    """
    if not rows:
        return {
            "best_day_pnl": None,
            "worst_day_pnl": None,
            "cumulative_pnl": 0.0,
            "max_drawdown_pnl": 0.0,
            "days_count": 0,
        }
    pnls = [float(r.get("realized_pnl") or 0) for r in rows]
    cum = 0.0
    peak = 0.0
    max_dd = 0.0
    for p in pnls:
        cum += p
        peak = max(peak, cum)
        max_dd = max(max_dd, peak - cum)
    return {
        "best_day_pnl": max(pnls),
        "worst_day_pnl": min(pnls),
        "cumulative_pnl": cum,
        "max_drawdown_pnl": max_dd,
        "days_count": len(rows),
    }
