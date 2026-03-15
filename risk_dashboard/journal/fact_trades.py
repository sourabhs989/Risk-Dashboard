"""
P1B: fact_trades — one row per stable_trade_id; sticky historical R(c) basis.

R semantics (explicit):
  R(plan): planned_risk_rupees + r_multiple_plan = pnl / planned_risk (NULL if no plan risk)
  R(c):    capital_base_rupees_c, risk_per_trade_pct_c, risk_per_trade_rupees_c (sticky);
           r_multiple_c = pnl / risk_per_trade_rupees_c (row’s own denom)
  R(m):    margin_base_rupees, risk_per_trade_rupees_m, r_multiple_m — NULL unless basis exists

IST: trade_date / exit_date = Asia/Kolkata calendar date from entry_time / exit_time
     (UTC Z converted; naive timestamps interpreted as IST).

See P1B_ANALYTICS_FOUNDATION.md, P1B_IMPLEMENTATION.md.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

try:
    from zoneinfo import ZoneInfo
    IST = ZoneInfo("Asia/Kolkata")
except ImportError:
    from datetime import timedelta
    IST = timezone(timedelta(hours=5, minutes=30))

from risk_dashboard.analytics_settings import (
    get_effective_capital_base_rupees,
    get_effective_risk_per_trade_pct,
)
from risk_dashboard.journal.db import get_journal_connection
from risk_dashboard.journal.models import TradeRow, TradePlanRow
from risk_dashboard.journal.repository import JournalRepository


def _parse_dt_ist(s: Optional[str]) -> Optional[datetime]:
    if not s or len(s) < 10:
        return None
    try:
        ts = s.replace("Z", "+00:00")
        dt = datetime.fromisoformat(ts)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=IST)
        return dt.astimezone(IST)
    except Exception:
        return None


def _holding_bucket(minutes: Optional[float]) -> Optional[str]:
    if minutes is None:
        return None
    if minutes < 60:
        return "<1h"
    if minutes < 240:
        return "1-4h"
    if minutes < 1440:
        return "4-24h"
    return ">24h"


def _planned_risk_and_r_plan(
    trade: TradeRow, plan: Optional[TradePlanRow]
) -> Tuple[Optional[float], Optional[float]]:
    planned_risk: Optional[float] = None
    if plan and plan.planned_risk_rupees and plan.planned_risk_rupees > 0:
        planned_risk = float(plan.planned_risk_rupees)
    elif plan and plan.planned_sl is not None and trade.avg_entry_price and trade.total_entry_qty:
        sl = float(plan.planned_sl)
        entry = trade.avg_entry_price
        qty = abs(trade.total_entry_qty or trade.net_quantity or 0)
        if qty > 0:
            if trade.direction == "LONG":
                pr = abs(entry - sl) * qty
            else:
                pr = abs(sl - entry) * qty
            if pr > 0:
                planned_risk = pr
    r_plan: Optional[float] = None
    if (
        planned_risk
        and planned_risk > 0
        and trade.status == "CLOSED"
        and trade.realized_pnl is not None
    ):
        r_plan = trade.realized_pnl / planned_risk
    return planned_risk, r_plan


FACT_TRADES_DDL = """
CREATE TABLE IF NOT EXISTS fact_trades (
    stable_trade_id TEXT PRIMARY KEY,
    trade_id INTEGER,
    tradingsymbol TEXT NOT NULL,
    exchange TEXT,
    product TEXT,
    direction TEXT,
    status TEXT,
    entry_time TEXT,
    exit_time TEXT,
    trade_date TEXT,
    exit_date TEXT,
    is_open INTEGER NOT NULL,
    is_closed INTEGER NOT NULL,
    holding_minutes REAL,
    holding_bucket TEXT,
    total_entry_qty INTEGER,
    total_exit_qty INTEGER,
    avg_entry_price REAL,
    avg_exit_price REAL,
    net_quantity INTEGER,
    realized_pnl REAL,
    is_win INTEGER,
    is_loss INTEGER,
    is_flat INTEGER,
    planned_risk_rupees REAL,
    r_multiple_plan REAL,
    capital_base_rupees_c REAL,
    risk_per_trade_pct_c REAL,
    risk_per_trade_rupees_c REAL NOT NULL,
    r_multiple_c REAL,
    margin_base_rupees REAL,
    risk_per_trade_rupees_m REAL,
    r_multiple_m REAL,
    has_plan INTEGER NOT NULL,
    has_risk_defined INTEGER NOT NULL,
    planned_entry REAL,
    planned_sl REAL,
    planned_target REAL,
    planned_rr REAL,
    strategy TEXT,
    strategy_label TEXT,
    notes_present INTEGER NOT NULL,
    mistakes_present INTEGER NOT NULL,
    screenshot_present INTEGER NOT NULL,
    entry_hour INTEGER,
    exit_hour INTEGER,
    entry_day_of_week INTEGER,
    exit_day_of_week INTEGER,
    instrument_type TEXT,
    segment TEXT,
    lot_size INTEGER,
    computed_at_utc TEXT NOT NULL
);
"""


def _fact_columns(conn: sqlite3.Connection) -> set:
    return {r[1] for r in conn.execute("PRAGMA table_info(fact_trades)").fetchall()}


def ensure_fact_trades_table(conn: sqlite3.Connection) -> None:
    conn.execute(FACT_TRADES_DDL)
    cols = _fact_columns(conn)
    if "capital_base_rupees_c" not in cols:
        conn.execute("ALTER TABLE fact_trades ADD COLUMN capital_base_rupees_c REAL")
    if "risk_per_trade_pct_c" not in cols:
        conn.execute("ALTER TABLE fact_trades ADD COLUMN risk_per_trade_pct_c REAL")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_fact_trades_exit_date ON fact_trades(exit_date)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_fact_trades_status ON fact_trades(status)"
    )


def _sticky_denom(old_row: Optional[Dict[str, Any]]) -> Tuple[float, float, float]:
    """Returns (capital_base, risk_pct, risk_rupees_c). New row if old missing denom."""
    if old_row:
        r = old_row.get("risk_per_trade_rupees_c")
        if r is not None and float(r) > 0:
            cap = old_row.get("capital_base_rupees_c")
            pct = old_row.get("risk_per_trade_pct_c")
            if cap is None or float(cap) <= 0:
                cap = float(r) * 100.0 / float(pct) if pct and float(pct) > 0 else get_effective_capital_base_rupees()
            if pct is None or float(pct) <= 0:
                pct = get_effective_risk_per_trade_pct()
            return float(cap), float(pct), float(r)
    cap = get_effective_capital_base_rupees()
    pct = get_effective_risk_per_trade_pct()
    return cap, pct, cap * pct / 100.0


def _row_to_fact(
    trade: TradeRow,
    plan: Optional[TradePlanRow],
    capital_base: float,
    risk_pct: float,
    risk_c: float,
    computed_at: str,
) -> Tuple[Any, ...]:
    stid = (trade.stable_trade_id or "").strip()
    if not stid:
        raise ValueError("stable_trade_id required")

    entry_dt = _parse_dt_ist(trade.entry_time)
    exit_dt = _parse_dt_ist(trade.exit_time)
    trade_date = entry_dt.date().isoformat() if entry_dt else (trade.entry_time[:10] if trade.entry_time else None)
    exit_date = exit_dt.date().isoformat() if exit_dt else (
        trade.exit_time[:10] if trade.exit_time and len(trade.exit_time) >= 10 else None
    )

    holding_minutes: Optional[float] = None
    if entry_dt and exit_dt:
        holding_minutes = (exit_dt - entry_dt).total_seconds() / 60.0

    pnl = trade.realized_pnl if trade.realized_pnl is not None else None
    is_closed = 1 if trade.status == "CLOSED" else 0
    is_open = 1 if trade.status == "OPEN" else 0
    is_win = 1 if (pnl is not None and pnl > 0) else 0
    is_loss = 1 if (pnl is not None and pnl < 0) else 0
    is_flat = 1 if (pnl is not None and pnl == 0) else 0

    planned_risk, r_plan = _planned_risk_and_r_plan(trade, plan)
    r_c: Optional[float] = None
    if is_closed and pnl is not None and risk_c > 0:
        r_c = pnl / risk_c

    has_plan = 1 if plan else 0
    has_risk = 1 if (planned_risk and planned_risk > 0) else 0

    notes_present = 1 if (plan and (plan.notes or "").strip()) else 0
    mistakes_present = 1 if (plan and (plan.mistakes or "").strip()) else 0
    screenshot_present = 1 if (plan and (plan.screenshot_path or "").strip()) else 0

    return (
        stid,
        trade.id,
        trade.tradingsymbol,
        trade.exchange,
        trade.product,
        trade.direction,
        trade.status,
        trade.entry_time,
        trade.exit_time,
        trade_date,
        exit_date,
        is_open,
        is_closed,
        holding_minutes,
        _holding_bucket(holding_minutes),
        trade.total_entry_qty,
        trade.total_exit_qty,
        trade.avg_entry_price,
        trade.avg_exit_price,
        trade.net_quantity,
        pnl,
        is_win if is_closed else 0,
        is_loss if is_closed else 0,
        is_flat if is_closed else 0,
        planned_risk,
        r_plan,
        capital_base,
        risk_pct,
        risk_c,
        r_c,
        None,
        None,
        None,
        has_plan,
        has_risk,
        float(plan.planned_entry) if plan else None,
        float(plan.planned_sl) if plan and plan.planned_sl is not None else None,
        float(plan.planned_target) if plan and plan.planned_target is not None else None,
        plan.planned_rr if plan else None,
        (plan.strategy or "") if plan else None,
        (plan.strategy_label or "") if plan else None,
        notes_present,
        mistakes_present,
        screenshot_present,
        entry_dt.hour if entry_dt else None,
        exit_dt.hour if exit_dt else None,
        entry_dt.weekday() if entry_dt else None,
        exit_dt.weekday() if exit_dt else None,
        trade.instrument_type,
        trade.segment,
        trade.lot_size,
        computed_at,
    )


INSERT_SQL = """INSERT OR REPLACE INTO fact_trades (
    stable_trade_id, trade_id, tradingsymbol, exchange, product, direction, status,
    entry_time, exit_time, trade_date, exit_date, is_open, is_closed,
    holding_minutes, holding_bucket, total_entry_qty, total_exit_qty,
    avg_entry_price, avg_exit_price, net_quantity, realized_pnl,
    is_win, is_loss, is_flat, planned_risk_rupees, r_multiple_plan,
    capital_base_rupees_c, risk_per_trade_pct_c, risk_per_trade_rupees_c, r_multiple_c,
    margin_base_rupees, risk_per_trade_rupees_m, r_multiple_m,
    has_plan, has_risk_defined, planned_entry, planned_sl, planned_target, planned_rr,
    strategy, strategy_label, notes_present, mistakes_present, screenshot_present,
    entry_hour, exit_hour, entry_day_of_week, exit_day_of_week,
    instrument_type, segment, lot_size, computed_at_utc
) VALUES (""" + ",".join(["?"] * 52) + ")"


def refresh_fact_trades() -> int:
    """
    Sync fact_trades to current trades. Preserves capital_base_rupees_c,
    risk_per_trade_pct_c, risk_per_trade_rupees_c per stable_trade_id when already set.
    """
    repo = JournalRepository()
    computed_at = datetime.now(timezone.utc).isoformat()

    with get_journal_connection() as conn:
        ensure_fact_trades_table(conn)
        old_rows = conn.execute("SELECT * FROM fact_trades").fetchall()
        old_by_stid = {dict(r)["stable_trade_id"]: dict(r) for r in old_rows}
        cur = conn.execute(
            "SELECT * FROM trades WHERE stable_trade_id IS NOT NULL AND stable_trade_id != ''"
        )
        rows = cur.fetchall()
        if not rows:
            conn.execute("DELETE FROM fact_trades")
            return 0

    from risk_dashboard.journal.repository import _row_to_trade

    trades: List[TradeRow] = [_row_to_trade(r) for r in rows]
    current_stids = {t.stable_trade_id for t in trades if t.stable_trade_id}
    stable_ids = list(current_stids)
    plan_by_stable = repo.get_plans_by_stable_trade_ids(stable_ids)

    batch: List[Tuple[Any, ...]] = []
    for t in trades:
        if not t.stable_trade_id:
            continue
        cap, pct, risk_c = _sticky_denom(old_by_stid.get(t.stable_trade_id))
        plan = plan_by_stable.get(t.stable_trade_id)
        try:
            batch.append(_row_to_fact(t, plan, cap, pct, risk_c, computed_at))
        except ValueError:
            continue

    with get_journal_connection() as conn:
        ensure_fact_trades_table(conn)
        conn.execute(
            f"DELETE FROM fact_trades WHERE stable_trade_id NOT IN ({','.join('?' * len(current_stids))})",
            list(current_stids),
        )
        if batch:
            conn.executemany(INSERT_SQL, batch)
    return len(batch)


def query_fact_trades(
    exit_from: Optional[str] = None,
    exit_to: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 5000,
) -> List[Dict[str, Any]]:
    with get_journal_connection() as conn:
        ensure_fact_trades_table(conn)
        q = "SELECT * FROM fact_trades WHERE 1=1"
        params: List[Any] = []
        if status:
            q += " AND status = ?"
            params.append(status)
        if exit_from:
            q += " AND (status = 'OPEN' OR (exit_date IS NOT NULL AND exit_date >= ?))"
            params.append(exit_from[:10])
        if exit_to:
            q += " AND (status = 'OPEN' OR (exit_date IS NOT NULL AND exit_date <= ?))"
            params.append(exit_to[:10])
        q += " ORDER BY entry_time DESC LIMIT ?"
        params.append(limit)
        cur = conn.execute(q, params)
        return [dict(r) for r in cur.fetchall()]


def aggregate_fact_closed(
    exit_from: Optional[str], exit_to: Optional[str]
) -> Dict[str, Any]:
    with get_journal_connection() as conn:
        ensure_fact_trades_table(conn)
        q = """
        SELECT
          COUNT(*) AS n,
          COALESCE(SUM(realized_pnl), 0) AS total_pnl,
          COALESCE(SUM(r_multiple_c), 0) AS total_r_c,
          SUM(CASE WHEN is_win = 1 THEN 1 ELSE 0 END) AS wins,
          SUM(CASE WHEN is_loss = 1 THEN 1 ELSE 0 END) AS losses,
          SUM(CASE WHEN is_flat = 1 THEN 1 ELSE 0 END) AS flats,
          COALESCE(SUM(CASE WHEN is_win = 1 THEN realized_pnl END), 0) AS gross_profit,
          COALESCE(SUM(CASE WHEN is_loss = 1 THEN ABS(realized_pnl) END), 0) AS gross_loss,
          AVG(CASE WHEN is_win = 1 THEN realized_pnl END) AS avg_win_inr,
          AVG(CASE WHEN is_loss = 1 THEN realized_pnl END) AS avg_loss_inr,
          AVG(CASE WHEN is_win = 1 THEN r_multiple_c END) AS avg_win_r_c,
          AVG(CASE WHEN is_loss = 1 THEN r_multiple_c END) AS avg_loss_r_c,
          AVG(holding_minutes) AS avg_holding_minutes
        FROM fact_trades
        WHERE is_closed = 1
        """
        params: List[Any] = []
        if exit_from:
            q += " AND exit_date >= ?"
            params.append(exit_from[:10])
        if exit_to:
            q += " AND exit_date <= ?"
            params.append(exit_to[:10])
        row = conn.execute(q, params).fetchone()
        return dict(row) if row else {}


def max_drawdown_r_c_closed_range(
    exit_from: Optional[str], exit_to: Optional[str]
) -> float:
    """
    Peak-to-trough drawdown on cumulative R(c), CLOSED trades ordered by exit_time.
    Matches legacy compute_summary ordering when r_multiple_c per row is used.
    """
    with get_journal_connection() as conn:
        ensure_fact_trades_table(conn)
        q = (
            "SELECT r_multiple_c, exit_time FROM fact_trades WHERE is_closed = 1 "
            "AND exit_time IS NOT NULL AND exit_time != ''"
        )
        params: List[Any] = []
        if exit_from:
            q += " AND exit_date >= ?"
            params.append(exit_from[:10])
        if exit_to:
            q += " AND exit_date <= ?"
            params.append(exit_to[:10])
        q += " ORDER BY exit_time ASC"
        rows = conn.execute(q, params).fetchall()
    cum = peak = 0.0
    max_dd = 0.0
    for r in rows:
        rc = r["r_multiple_c"]
        if rc is None:
            continue
        cum += float(rc)
        peak = max(peak, cum)
        max_dd = max(max_dd, peak - cum)
    return max_dd


def load_facts_by_stable_trade_ids(stable_ids: List[str]) -> Dict[str, Dict[str, Any]]:
    """Map stable_trade_id -> fact row (R(c) sticky fields)."""
    if not stable_ids:
        return {}
    with get_journal_connection() as conn:
        ensure_fact_trades_table(conn)
        placeholders = ",".join("?" * len(stable_ids))
        cur = conn.execute(
            f"SELECT * FROM fact_trades WHERE stable_trade_id IN ({placeholders})",
            stable_ids,
        )
        return {dict(r)["stable_trade_id"]: dict(r) for r in cur.fetchall()}


def fact_breakdown_strategy(
    exit_from: Optional[str] = None, exit_to: Optional[str] = None
) -> List[Dict[str, Any]]:
    with get_journal_connection() as conn:
        ensure_fact_trades_table(conn)
        q = """
        SELECT COALESCE(NULLIF(TRIM(strategy), ''), '(none)') AS dim,
          COUNT(*) AS n, COALESCE(SUM(realized_pnl), 0) AS total_pnl,
          COALESCE(SUM(r_multiple_c), 0) AS total_r_c
        FROM fact_trades WHERE is_closed = 1
        """
        params: List[Any] = []
        if exit_from:
            q += " AND exit_date >= ?"
            params.append(exit_from[:10])
        if exit_to:
            q += " AND exit_date <= ?"
            params.append(exit_to[:10])
        q += " GROUP BY dim ORDER BY total_pnl DESC"
        return [dict(r) for r in conn.execute(q, params).fetchall()]


def fact_breakdown_symbol(
    exit_from: Optional[str] = None, exit_to: Optional[str] = None, limit: int = 50
) -> List[Dict[str, Any]]:
    with get_journal_connection() as conn:
        ensure_fact_trades_table(conn)
        q = """
        SELECT tradingsymbol AS dim,
          COUNT(*) AS n, COALESCE(SUM(realized_pnl), 0) AS total_pnl,
          COALESCE(SUM(r_multiple_c), 0) AS total_r_c
        FROM fact_trades WHERE is_closed = 1
        """
        params: List[Any] = []
        if exit_from:
            q += " AND exit_date >= ?"
            params.append(exit_from[:10])
        if exit_to:
            q += " AND exit_date <= ?"
            params.append(exit_to[:10])
        q += " GROUP BY tradingsymbol ORDER BY ABS(total_pnl) DESC LIMIT ?"
        params.append(limit)
        return [dict(r) for r in conn.execute(q, params).fetchall()]


def fact_breakdown_entry_hour(
    exit_from: Optional[str] = None, exit_to: Optional[str] = None
) -> List[Dict[str, Any]]:
    with get_journal_connection() as conn:
        ensure_fact_trades_table(conn)
        q = """
        SELECT entry_hour AS dim,
          COUNT(*) AS n, COALESCE(SUM(realized_pnl), 0) AS total_pnl
        FROM fact_trades WHERE is_closed = 1 AND entry_hour IS NOT NULL
        """
        params: List[Any] = []
        if exit_from:
            q += " AND exit_date >= ?"
            params.append(exit_from[:10])
        if exit_to:
            q += " AND exit_date <= ?"
            params.append(exit_to[:10])
        q += " GROUP BY entry_hour ORDER BY entry_hour"
        return [dict(r) for r in conn.execute(q, params).fetchall()]


def fact_breakdown_holding_bucket(
    exit_from: Optional[str] = None, exit_to: Optional[str] = None
) -> List[Dict[str, Any]]:
    with get_journal_connection() as conn:
        ensure_fact_trades_table(conn)
        q = """
        SELECT COALESCE(holding_bucket, '(unknown)') AS dim,
          COUNT(*) AS n, COALESCE(SUM(realized_pnl), 0) AS total_pnl
        FROM fact_trades WHERE is_closed = 1
        """
        params: List[Any] = []
        if exit_from:
            q += " AND exit_date >= ?"
            params.append(exit_from[:10])
        if exit_to:
            q += " AND exit_date <= ?"
            params.append(exit_to[:10])
        q += " GROUP BY dim ORDER BY n DESC"
        return [dict(r) for r in conn.execute(q, params).fetchall()]
