"""
Journal repository: data access for executions, trades, trade_plans.
Interface implemented for SQLite; swappable later.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from risk_dashboard.journal.db import get_journal_connection
from risk_dashboard.storage.daily_summary import exit_date_ist
from risk_dashboard.journal.models import ExecutionRow, TradeRow, TradePlanRow
from risk_dashboard.storage.deleted_positions import (
    build_position_key_from_trade_row,
    get_deleted_position_keys,
    is_position_key_deleted,
)

logger = logging.getLogger(__name__)


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


class JournalRepository:
    """Repository for journal persistence. SQLite implementation."""

    # --- Ingestion batches (P0 lineage) ---

    def create_ingestion_batch(
        self,
        source: str,
        *,
        file_name: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> int:
        """Insert batch with status STARTED; return batch id."""
        now = _now_utc()
        with get_journal_connection() as conn:
            conn.execute(
                """
                INSERT INTO ingestion_batches (source, started_at, status, file_name, notes, created_at)
                VALUES (?, ?, 'STARTED', ?, ?, ?)
                """,
                (source, now, file_name, notes or "", now),
            )
            return int(conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"])

    def complete_ingestion_batch(
        self,
        batch_id: int,
        status: str = "COMPLETED",
        notes: Optional[str] = None,
    ) -> None:
        """Mark batch COMPLETED or FAILED."""
        now = _now_utc()
        with get_journal_connection() as conn:
            if notes is not None:
                conn.execute(
                    "UPDATE ingestion_batches SET completed_at = ?, status = ?, notes = ? WHERE id = ?",
                    (now, status, notes, batch_id),
                )
            else:
                conn.execute(
                    "UPDATE ingestion_batches SET completed_at = ?, status = ? WHERE id = ?",
                    (now, status, batch_id),
                )

    # --- Executions ---

    def upsert_execution(
        self,
        order_id: str,
        exchange_timestamp: str,
        tradingsymbol: str,
        exchange: str,
        transaction_type: str,
        quantity: int,
        price: float,
        product: str,
        segment: str,
        instrument_type: Optional[str] = None,
        source: str = "kite",
        trade_id: Optional[str] = None,
        ingestion_batch_id: Optional[int] = None,
    ) -> bool:
        """
        Insert execution or ignore if duplicate (idempotent). Returns True if inserted.

        Dedup: trade_id first (when present). Duplicate = same trade_id already in DB.
        Fallback: when trade_id absent, duplicate = same (order_id, exchange_timestamp,
        transaction_type, quantity, price).
        """
        trade_id_val = (trade_id or "").strip() or None
        with get_journal_connection() as conn:
            try:
                conn.execute(
                    """
                    INSERT INTO executions (
                        trade_id, order_id, exchange_timestamp, tradingsymbol, exchange,
                        instrument_type, transaction_type, quantity, price, product, segment, source, created_at,
                        ingestion_batch_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        trade_id_val,
                        order_id,
                        exchange_timestamp,
                        tradingsymbol,
                        exchange,
                        instrument_type or "",
                        transaction_type,
                        quantity,
                        price,
                        product,
                        segment,
                        source,
                        _now_utc(),
                        ingestion_batch_id,
                    ),
                )
                return True
            except sqlite3.IntegrityError:  # unique constraint (trade_id or legacy composite)
                return False

    def get_executions(
        self,
        exchange: Optional[str] = None,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
        limit: Optional[int] = 5000,
    ) -> List[ExecutionRow]:
        """Get executions, optionally filtered. Ordered by exchange_timestamp asc. limit=None = no limit."""
        with get_journal_connection() as conn:
            q = "SELECT * FROM executions WHERE 1=1"
            params: List = []
            if exchange:
                q += " AND exchange = ?"
                params.append(exchange)
            if from_date:
                q += " AND date(exchange_timestamp) >= date(?)"
                params.append(from_date)
            if to_date:
                q += " AND date(exchange_timestamp) <= date(?)"
                params.append(to_date)
            q += " ORDER BY exchange_timestamp ASC, id ASC"
            if limit is not None:
                q += " LIMIT ?"
                params.append(limit)
            rows = conn.execute(q, params).fetchall()
        return [_row_to_execution(r) for r in rows]

    def get_executions_as_order_like_list(
        self,
        exchange: Optional[str] = None,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Return executions as order-like dicts for order_trade_builder (status COMPLETE implied).
        Includes source and execution_id for cross-source overlap filtering."""
        rows = self.get_executions(exchange=exchange, from_date=from_date, to_date=to_date, limit=None)
        return [
            {
                "order_id": e.order_id,
                "tradingsymbol": e.tradingsymbol,
                "exchange_timestamp": e.exchange_timestamp,
                "transaction_type": e.transaction_type,
                "filled_quantity": e.quantity,
                "average_price": e.price,
                "exchange": e.exchange,
                "product": e.product,
                "status": "COMPLETE",
                "source": getattr(e, "source", None) or "kite",
                "execution_id": e.id,
            }
            for e in rows
        ]

    def get_executions_by_instrument(
        self, exchange: str, tradingsymbol: str, product: str
    ) -> List[ExecutionRow]:
        """All executions for one instrument, ordered by exchange_timestamp."""
        with get_journal_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM executions
                WHERE exchange = ? AND tradingsymbol = ? AND product = ?
                ORDER BY exchange_timestamp ASC
                """,
                (exchange, tradingsymbol, product),
            ).fetchall()
        return [_row_to_execution(r) for r in rows]

    def get_max_execution_id(self) -> Optional[int]:
        """Max id in executions (for incremental grouping if needed)."""
        with get_journal_connection() as conn:
            row = conn.execute("SELECT MAX(id) AS mx FROM executions").fetchone()
            return row["mx"] if row and row["mx"] is not None else None

    # --- Trades ---

    def upsert_trade(
        self,
        tradingsymbol: str,
        exchange: str,
        product: str,
        direction: str,
        entry_time: str,
        exit_time: Optional[str],
        status: str,
        net_quantity: int,
        total_entry_qty: int,
        total_exit_qty: int,
        avg_entry_price: float,
        avg_exit_price: float,
        realized_pnl: Optional[float],
        created_at: str,
        updated_at: str,
    ) -> int:
        """Insert or replace trade by (exchange, tradingsymbol, product, entry_time). Returns id."""
        with get_journal_connection() as conn:
            conn.execute(
                """
                INSERT INTO trades (
                    tradingsymbol, exchange, product, direction, entry_time, exit_time,
                    status, net_quantity, total_entry_qty, total_exit_qty,
                    avg_entry_price, avg_exit_price, realized_pnl, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(exchange, tradingsymbol, product, entry_time) DO UPDATE SET
                    exit_time = excluded.exit_time,
                    status = excluded.status,
                    net_quantity = excluded.net_quantity,
                    total_entry_qty = excluded.total_entry_qty,
                    total_exit_qty = excluded.total_exit_qty,
                    avg_entry_price = excluded.avg_entry_price,
                    avg_exit_price = excluded.avg_exit_price,
                    realized_pnl = excluded.realized_pnl,
                    updated_at = excluded.updated_at
                """,
                (
                    tradingsymbol,
                    exchange,
                    product,
                    direction,
                    entry_time,
                    exit_time,
                    status,
                    net_quantity,
                    total_entry_qty,
                    total_exit_qty,
                    avg_entry_price,
                    avg_exit_price,
                    realized_pnl,
                    created_at,
                    updated_at,
                ),
            )
            row = conn.execute(
                "SELECT id FROM trades WHERE exchange = ? AND tradingsymbol = ? AND product = ? AND entry_time = ?",
                (exchange, tradingsymbol, product, entry_time),
            ).fetchone()
            return row["id"]

    def replace_trades_from_built(self, built_trades: List[Any]) -> int:
        """
        Rebuild trades from order_trade_builder without DELETE-all (preserves row ids per stable_trade_id).
        Upserts by BuiltTrade.trade_id → trades.stable_trade_id; removes trades no longer in build.
        Relinks trade_plans / plan_to_trade_links integer trade_id from stable_trade_id.
        """
        now = _now_utc()
        seen_stable: Set[str] = set()
        unique: List[Any] = []
        for t in built_trades:
            sid = (getattr(t, "trade_id", None) or "").strip()
            if not sid:
                continue
            if sid in seen_stable:
                continue
            seen_stable.add(sid)
            unique.append(t)
        built_trades = unique
        stable_ids = list(seen_stable)
        with get_journal_connection() as conn:
            for t in built_trades:
                entry_ids_json = json.dumps(getattr(t, "entry_order_ids", []) or [])
                exit_ids_json = json.dumps(getattr(t, "exit_order_ids", []) or [])
                net_qty = int(getattr(t, "net_quantity", 0))
                entry_qty = int(t.qty_opened)
                exit_qty = int(t.qty_closed)
                avg_exit = float(t.avg_exit_price) if t.avg_exit_price is not None else 0.0
                realized = float(t.realized_pnl) if t.realized_pnl is not None else None
                stable = getattr(t, "trade_id", None) or ""
                row = conn.execute(
                    "SELECT id FROM trades WHERE stable_trade_id = ? LIMIT 1",
                    (stable,),
                ).fetchone()
                if row:
                    tid = row["id"]
                    conn.execute(
                        """
                        UPDATE trades SET
                            tradingsymbol = ?, exchange = ?, product = ?, direction = ?,
                            entry_time = ?, exit_time = ?, status = ?, net_quantity = ?,
                            total_entry_qty = ?, total_exit_qty = ?, avg_entry_price = ?,
                            avg_exit_price = ?, realized_pnl = ?, entry_order_ids = ?, exit_order_ids = ?,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            t.tradingsymbol,
                            t.exchange,
                            t.product,
                            t.direction,
                            t.open_time,
                            t.close_time,
                            t.status,
                            net_qty,
                            entry_qty,
                            exit_qty,
                            float(t.avg_entry_price),
                            avg_exit,
                            realized,
                            entry_ids_json,
                            exit_ids_json,
                            now,
                            tid,
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO trades (
                            stable_trade_id, tradingsymbol, exchange, product, direction, entry_time, exit_time,
                            status, net_quantity, total_entry_qty, total_exit_qty,
                            avg_entry_price, avg_exit_price, realized_pnl,
                            entry_order_ids, exit_order_ids, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            stable,
                            t.tradingsymbol,
                            t.exchange,
                            t.product,
                            t.direction,
                            t.open_time,
                            t.close_time,
                            t.status,
                            net_qty,
                            entry_qty,
                            exit_qty,
                            float(t.avg_entry_price),
                            avg_exit,
                            realized,
                            entry_ids_json,
                            exit_ids_json,
                            now,
                            now,
                        ),
                    )
            if stable_ids:
                placeholders = ",".join("?" * len(stable_ids))
                conn.execute(
                    f"DELETE FROM trades WHERE stable_trade_id IS NULL OR stable_trade_id NOT IN ({placeholders})",
                    stable_ids,
                )
            else:
                conn.execute("DELETE FROM trades")
            self._relink_plans_to_trades_conn(conn)
        return len(built_trades)

    def _relink_plans_to_trades_conn(self, conn: sqlite3.Connection) -> None:
        """Set trade_id from stable_trade_id for plans and links (same connection, no commit)."""
        conn.execute("""
            UPDATE trade_plans SET trade_id = (
                SELECT id FROM trades t WHERE t.stable_trade_id = trade_plans.stable_trade_id LIMIT 1
            )
            WHERE stable_trade_id IS NOT NULL AND stable_trade_id != ''
        """)
        conn.execute("""
            UPDATE plan_to_trade_links SET trade_id = (
                SELECT id FROM trades t WHERE t.stable_trade_id = plan_to_trade_links.stable_trade_id LIMIT 1
            )
            WHERE stable_trade_id IS NOT NULL AND stable_trade_id != ''
        """)

    def clear_executions_and_trades(self) -> Tuple[int, int]:
        """Delete all rows from executions and trades. Returns (executions_deleted, trades_deleted)."""
        with get_journal_connection() as conn:
            cur = conn.execute("SELECT COUNT(*) AS n FROM executions")
            exec_count = cur.fetchone()["n"]
            cur = conn.execute("SELECT COUNT(*) AS n FROM trades")
            trade_count = cur.fetchone()["n"]
            conn.execute("DELETE FROM executions")
            conn.execute("DELETE FROM trades")
            logger.info("clear_executions_and_trades: deleted %s executions, %s trades", exec_count, trade_count)
            return exec_count, trade_count

    def clear_csv_import_executions(
        self,
        tradingsymbol: Optional[str] = None,
    ) -> int:
        """
        Delete executions with source='csv_import'. Use before re-importing historic
        tradebook files to fix bad dedup. Kite-synced executions are preserved.
        If tradingsymbol is given, only that symbol is cleared.
        Returns count deleted. Call rebuild_trades_from_executions() after.
        """
        with get_journal_connection() as conn:
            q = "SELECT COUNT(*) AS n FROM executions WHERE source = 'csv_import'"
            del_q = "DELETE FROM executions WHERE source = 'csv_import'"
            params: List[Any] = []
            if tradingsymbol:
                sym = (tradingsymbol or "").strip()
                if sym:
                    q += " AND tradingsymbol = ?"
                    del_q += " AND tradingsymbol = ?"
                    params.append(sym)
            cur = conn.execute(q, params)
            count = cur.fetchone()["n"]
            conn.execute(del_q, params)
            logger.info("clear_csv_import_executions: deleted %s rows%s", count, f" (tradingsymbol={tradingsymbol!r})" if tradingsymbol else "")
            return count

    def get_trades(
        self,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
        status: Optional[str] = None,
        symbol_filter: Optional[str] = None,
        limit: int = 2000,
    ) -> List[TradeRow]:
        """
        Fetch trades with date/status/symbol filters. Date filter applies only to CLOSED trades.

        CLOSED date filter uses **IST exit calendar date** (same grain as daily_summary / P1B).
        SQL uses a widened UTC substring window, then Python filters by exit_date_ist so Journal
        totals reconcile with Performance (daily_summary).
        """
        fd = from_date[:10] if from_date else None
        td = to_date[:10] if to_date else None
        sym_clause = ""
        sym_params: List = []
        if symbol_filter:
            sym_clause = " AND (tradingsymbol LIKE ? OR exchange LIKE ?)"
            p = f"%{symbol_filter}%"
            sym_params = [p, p]

        def _wide_utc_low(dstr: str) -> str:
            return (date.fromisoformat(dstr) - timedelta(days=4)).isoformat()

        def _wide_utc_high(dstr: str) -> str:
            return (date.fromisoformat(dstr) + timedelta(days=4)).isoformat()

        def _closed_ist_in_range(t: TradeRow) -> bool:
            ed = exit_date_ist(t.exit_time)
            if not ed:
                return False
            if fd and ed < fd:
                return False
            if td and ed > td:
                return False
            return True

        trades = []

        with get_journal_connection() as conn:
            if status == "OPEN":
                q = "SELECT * FROM trades WHERE status = 'OPEN'" + sym_clause + " ORDER BY entry_time DESC LIMIT ?"
                params = sym_params + [int(limit) if limit is not None else 2000]
                rows = conn.execute(q, params).fetchall()
                trades = [_row_to_trade(r) for r in rows]

            elif status == "CLOSED":
                q = "SELECT * FROM trades WHERE status = 'CLOSED' AND exit_time IS NOT NULL" + sym_clause
                params = list(sym_params)
                if fd and td:
                    q += " AND substr(exit_time, 1, 10) >= ? AND substr(exit_time, 1, 10) <= ?"
                    params.extend([_wide_utc_low(fd), _wide_utc_high(td)])
                elif fd:
                    q += " AND substr(exit_time, 1, 10) >= ?"
                    params.append(_wide_utc_low(fd))
                elif td:
                    q += " AND substr(exit_time, 1, 10) <= ?"
                    params.append(_wide_utc_high(td))
                q += " ORDER BY exit_time DESC LIMIT ?"
                params.append(50_000 if (fd or td) else min(int(limit) if limit else 2000, 10_000))
                rows = conn.execute(q, params).fetchall()
                trades = [_row_to_trade(r) for r in rows]
                if fd or td:
                    trades = [t for t in trades if _closed_ist_in_range(t)]

            elif fd or td:
                # ALL / None + date range: OPEN + CLOSED filtered by IST exit date
                q_open = "SELECT * FROM trades WHERE status = 'OPEN'" + sym_clause + " ORDER BY entry_time DESC LIMIT ?"
                open_rows = conn.execute(q_open, sym_params + [500]).fetchall()
                open_trades = [_row_to_trade(r) for r in open_rows]
                q_closed = "SELECT * FROM trades WHERE status = 'CLOSED' AND exit_time IS NOT NULL" + sym_clause
                pc = list(sym_params)
                if fd and td:
                    q_closed += " AND substr(exit_time, 1, 10) >= ? AND substr(exit_time, 1, 10) <= ?"
                    pc.extend([_wide_utc_low(fd), _wide_utc_high(td)])
                elif fd:
                    q_closed += " AND substr(exit_time, 1, 10) >= ?"
                    pc.append(_wide_utc_low(fd))
                else:
                    q_closed += " AND substr(exit_time, 1, 10) <= ?"
                    pc.append(_wide_utc_high(td))
                q_closed += " ORDER BY exit_time DESC LIMIT ?"
                pc.append(50_000)
                closed_trades = []
                for r in conn.execute(q_closed, pc).fetchall():
                    t = _row_to_trade(r)
                    if _closed_ist_in_range(t):
                        closed_trades.append(t)
                seen: Set[int] = set()
                merged: List[TradeRow] = []
                for t in open_trades + closed_trades:
                    if t.id is None or t.id not in seen:
                        if t.id is not None:
                            seen.add(t.id)
                        merged.append(t)
                merged.sort(key=lambda x: x.entry_time or "", reverse=True)
                cap = max(int(limit) if limit is not None else 2000, 10_000)
                trades = merged[:cap]

            else:
                q = "SELECT * FROM trades WHERE 1=1" + sym_clause + " ORDER BY entry_time DESC LIMIT ?"
                rows = conn.execute(q, sym_params + [int(limit) if limit is not None else 2000]).fetchall()
                trades = [_row_to_trade(r) for r in rows]

        deleted_keys = get_deleted_position_keys()
        if deleted_keys:
            trades = [
                t for t in trades
                if not is_position_key_deleted(build_position_key_from_trade_row(t), deleted_keys)
            ]
        return trades

    def get_open_trades(self) -> List[TradeRow]:
        """All OPEN trades (excludes PENDING_EXPIRED and CLOSED)."""
        return self.get_trades(status="OPEN", limit=500)

    def update_trade_expiry_fields(
        self,
        trade_id: int,
        *,
        status: str,
        closed_reason: Optional[str] = None,
        closed_at: Optional[str] = None,
        exit_time: Optional[str] = None,
        computed_expiry_date: Optional[str] = None,
        expiry_parse_type: Optional[str] = None,
        avg_exit_price: Optional[float] = None,
    ) -> None:
        """Update trade for expiry reconciliation (PENDING_EXPIRED or CLOSED with EXPIRED)."""
        with get_journal_connection() as conn:
            updates = ["status = ?", "updated_at = ?"]
            params: List[Any] = [status, _now_utc()]
            if status == "CLOSED":
                updates.append("total_exit_qty = (SELECT total_entry_qty FROM trades WHERE id = ?)")
                params.append(trade_id)
            if closed_reason is not None:
                updates.append("closed_reason = ?")
                params.append(closed_reason)
            if closed_at is not None:
                updates.append("closed_at = ?")
                params.append(closed_at)
            if exit_time is not None:
                updates.append("exit_time = ?")
                params.append(exit_time)
            if computed_expiry_date is not None:
                updates.append("computed_expiry_date = ?")
                params.append(computed_expiry_date)
            if expiry_parse_type is not None:
                updates.append("expiry_parse_type = ?")
                params.append(expiry_parse_type)
            if avg_exit_price is not None:
                updates.append("avg_exit_price = ?")
                params.append(avg_exit_price)
            params.append(trade_id)
            conn.execute(
                f"UPDATE trades SET {', '.join(updates)} WHERE id = ?",
                params,
            )

    def get_expiry_candidate_by_trade_id(self, trade_id: int, candidate_status: str = "PENDING") -> Optional[Dict[str, Any]]:
        """Return one PENDING candidate for this trade_id if any."""
        with get_journal_connection() as conn:
            row = conn.execute(
                "SELECT id, trade_id, computed_expiry_date, detected_at, reason, candidate_status FROM trade_expiry_candidates WHERE trade_id = ? AND candidate_status = ? LIMIT 1",
                (trade_id, candidate_status),
            ).fetchone()
            return dict(row) if row else None

    def get_expiry_candidates(self, candidate_status: str = "PENDING") -> List[Dict[str, Any]]:
        """Return expiry candidates with trade details. candidate_status: PENDING | CONFIRMED | DISMISSED."""
        with get_journal_connection() as conn:
            rows = conn.execute(
                """
                SELECT c.id AS candidate_id, c.trade_id, c.computed_expiry_date, c.detected_at, c.reason, c.candidate_status, c.notes,
                       t.tradingsymbol, t.exchange, t.entry_time, t.total_entry_qty, t.direction, t.avg_entry_price, t.status AS trade_status
                FROM trade_expiry_candidates c
                JOIN trades t ON t.id = c.trade_id
                WHERE c.candidate_status = ?
                ORDER BY c.detected_at DESC
                """,
                (candidate_status,),
            ).fetchall()
            return [dict(r) for r in rows]

    def insert_expiry_candidate(
        self,
        trade_id: int,
        computed_expiry_date: str,
        reason: str,
        parse_type: Optional[str] = None,
    ) -> int:
        """Insert a new expiry candidate. Returns candidate id."""
        now = _now_utc()
        with get_journal_connection() as conn:
            conn.execute(
                """
                INSERT INTO trade_expiry_candidates (trade_id, computed_expiry_date, detected_at, reason, candidate_status, notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'PENDING', NULL, ?, ?)
                """,
                (trade_id, computed_expiry_date, now, reason, now, now),
            )
            row = conn.execute("SELECT last_insert_rowid() AS id").fetchone()
            return row["id"]

    def update_expiry_candidate_status(
        self,
        candidate_id: int,
        candidate_status: str,
        notes: Optional[str] = None,
    ) -> None:
        """Mark candidate as CONFIRMED or DISMISSED."""
        with get_journal_connection() as conn:
            conn.execute(
                """
                UPDATE trade_expiry_candidates SET candidate_status = ?, notes = ?, updated_at = ? WHERE id = ?
                """,
                (candidate_status, notes or None, _now_utc(), candidate_id),
            )

    # --- Instrument master (expiry-driven reconciliation) ---

    def get_instrument_by_exchange_symbol(
        self, exchange: str, tradingsymbol: str
    ) -> Optional[Dict[str, Any]]:
        """Fetch instrument from master by exchange + tradingsymbol."""
        with get_journal_connection() as conn:
            row = conn.execute(
                """
                SELECT exchange, tradingsymbol, instrument_token, name, segment,
                       instrument_type, expiry, strike, tick_size, lot_size
                FROM instrument_master_current
                WHERE exchange = ? AND tradingsymbol = ? AND is_active_in_latest_dump = 1
                LIMIT 1
                """,
                (exchange.strip(), tradingsymbol.strip()),
            ).fetchone()
            return dict(row) if row else None

    def update_trade_expiry_metadata(
        self,
        trade_id: int,
        *,
        expiry_date: Optional[str] = None,
        instrument_type: Optional[str] = None,
        segment: Optional[str] = None,
        lot_size: Optional[int] = None,
    ) -> None:
        """Enrich trade with expiry metadata from instrument master."""
        with get_journal_connection() as conn:
            updates = ["updated_at = ?"]
            params: List[Any] = [_now_utc()]
            if expiry_date is not None:
                updates.append("expiry_date = ?")
                params.append(expiry_date)
            if instrument_type is not None:
                updates.append("instrument_type = ?")
                params.append(instrument_type)
            if segment is not None:
                updates.append("segment = ?")
                params.append(segment)
            if lot_size is not None:
                updates.append("lot_size = ?")
                params.append(lot_size)
            if len(params) > 1:
                params.append(trade_id)
                conn.execute(
                    f"UPDATE trades SET {', '.join(updates)} WHERE id = ?",
                    params,
                )

    def update_trade_recon_fields(
        self,
        trade_id: int,
        *,
        recon_status: Optional[str] = None,
        recon_notes: Optional[str] = None,
    ) -> None:
        """Update recon_status and recon_notes for expiry reconciliation."""
        with get_journal_connection() as conn:
            updates = ["updated_at = ?"]
            params: List[Any] = [_now_utc()]
            if recon_status is not None:
                updates.append("recon_status = ?")
                params.append(recon_status)
            if recon_notes is not None:
                updates.append("recon_notes = ?")
                params.append(recon_notes)
            params.append(trade_id)
            conn.execute(
                f"UPDATE trades SET {', '.join(updates)} WHERE id = ?",
                params,
            )

    def close_trade_as_expired(
        self,
        trade_id: int,
        closed_at: str,
        total_exit_qty: int,
        exit_time: Optional[str] = None,
        realized_pnl: Optional[float] = None,
        closed_reason: str = "EXPIRED",
        recon_notes: Optional[str] = None,
    ) -> None:
        """Mark trade as CLOSED with expiry reason (auto-closure).
        exit_time: contract expiry date (default closed_at). realized_pnl: computed from entry vs 0.
        closed_reason: 'EXPIRED' (from instrument dump) or 'EXPIRED_SYMBOL_PARSED' (from symbol parse).
        recon_notes: optional override; default text per closed_reason.
        """
        exit_ts = exit_time if exit_time else closed_at
        pnl_val = realized_pnl if realized_pnl is not None else 0.0
        notes = recon_notes if recon_notes is not None else (
            "Auto-closed: contract expired, no position in broker" if closed_reason == "EXPIRED"
            else "Expiry inferred from symbol (contract not in instruments dump)"
        )
        with get_journal_connection() as conn:
            conn.execute(
                """
                UPDATE trades SET
                    status = 'CLOSED',
                    closed_reason = ?,
                    close_source = 'SYSTEM_EXPIRY_RECON',
                    closed_by_system = 1,
                    is_expiry_closed = 1,
                    recon_status = 'CLOSED_EXPIRED',
                    recon_notes = ?,
                    exit_time = ?,
                    closed_at = ?,
                    total_exit_qty = ?,
                    avg_exit_price = 0.0,
                    exit_price_source = 'NONE',
                    estimated_exit_price = NULL,
                    realized_pnl = ?,
                    expiry_reconciled_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (closed_reason, notes, exit_ts, closed_at, total_exit_qty, pnl_val, closed_at, _now_utc(), trade_id),
            )

    def resolve_recon_flags_journal_missing_for_position(
        self,
        exchange: str,
        tradingsymbol: str,
        product: Optional[str] = None,
    ) -> int:
        """Resolve OPEN flags of type JOURNAL_OPEN_MISSING_IN_BROKER for this position.
        Call after closing a trade by expiry so the suspicious alert disappears.
        Returns count resolved."""
        now = _now_utc()
        with get_journal_connection() as conn:
            cur = conn.execute(
                """
                UPDATE reconciliation_flags SET status = 'RESOLVED', resolved_at = ?, updated_at = ?
                WHERE status = 'OPEN' AND flag_type = 'JOURNAL_OPEN_MISSING_IN_BROKER'
                AND exchange = ? AND tradingsymbol = ? AND COALESCE(product, '') = COALESCE(?, '')
                """,
                (now, now, exchange.strip(), tradingsymbol.strip(), (product or "").strip()),
            )
            return cur.rowcount

    def get_trades_date_range(self) -> Tuple[Optional[str], Optional[str]]:
        """Return (min_yyyy_mm, max_yyyy_mm) of entry_time in trades, or (None, None) if empty."""
        with get_journal_connection() as conn:
            row = conn.execute(
                "SELECT MIN(substr(entry_time, 1, 7)) AS mn, MAX(substr(entry_time, 1, 7)) AS mx FROM trades WHERE entry_time IS NOT NULL"
            ).fetchone()
            if row and row["mn"] and row["mx"]:
                return (row["mn"], row["mx"])
            return (None, None)

    def get_trades_for_display(
        self,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
        status: Optional[str] = None,
        symbol_filter: Optional[str] = None,
        limit: int = 2000,
    ) -> List[dict]:
        """
        Trades in date range, returned as display-ready dicts (no UI formatting).
        Keys: Date, Symbol, Direction, Entry time, Exit time, Status, Qty, Avg entry, Avg exit, PnL.
        """
        trades = self.get_trades(
            from_date=from_date,
            to_date=to_date,
            status=status,
            symbol_filter=symbol_filter,
            limit=limit,
        )
        out = []
        for t in trades:
            entry_ts = t.entry_time or ""
            exit_ts = t.exit_time or ""
            # For OPEN show current position size (|net_quantity|); for CLOSED show trade size (total_entry_qty)
            qty_display = abs(t.net_quantity) if t.status == "OPEN" else (t.total_entry_qty or 0)
            out.append({
                "Date": entry_ts[:10] if len(entry_ts) >= 10 else "",
                "Symbol": t.tradingsymbol,
                "Direction": t.direction,
                "Entry time": entry_ts[11:19] if len(entry_ts) > 11 else entry_ts,
                "Exit time": exit_ts[11:19] if len(exit_ts) > 11 else exit_ts,
                "Status": t.status,
                "Qty": qty_display,
                "Avg entry": round(t.avg_entry_price, 2),
                "Avg exit": round(t.avg_exit_price, 2) if t.avg_exit_price is not None else None,
                "PnL": round(t.realized_pnl, 2) if t.realized_pnl is not None else None,
            })
        return out

    def get_trades_by_date_for_display(
        self,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
        status: Optional[str] = None,
        symbol_filter: Optional[str] = None,
        limit: int = 2000,
    ) -> List[Tuple[str, List[dict]]]:
        """
        Trades in date range, grouped by entry date, as display-ready rows.
        Returns list of (date_str, list of row dicts), sorted by date desc.
        """
        trades = self.get_trades(
            from_date=from_date,
            to_date=to_date,
            status=status,
            symbol_filter=symbol_filter,
            limit=limit,
        )
        by_date: dict = {}
        for t in trades:
            et = t.entry_time or ""
            dt = et[:10] if len(et) >= 10 else et
            if not dt:
                continue
            if dt not in by_date:
                by_date[dt] = []
            entry_ts = t.entry_time or ""
            exit_ts = t.exit_time or ""
            by_date[dt].append({
                "Date": dt,
                "Symbol": t.tradingsymbol,
                "Direction": t.direction,
                "Entry time": entry_ts[11:19] if len(entry_ts) > 11 else entry_ts,
                "Exit time": exit_ts[11:19] if len(exit_ts) > 11 else exit_ts,
                "Status": t.status,
                "Qty": t.total_entry_qty,
                "Avg entry": round(t.avg_entry_price, 2),
                "Avg exit": round(t.avg_exit_price, 2) if t.avg_exit_price is not None else None,
                "PnL": round(t.realized_pnl, 2) if t.realized_pnl is not None else None,
            })
        return [(d, by_date[d]) for d in sorted(by_date.keys(), reverse=True)]

    # --- Trade plans ---

    def upsert_strategy_label(self, label: str) -> None:
        """Insert strategy label if not exists (for typeahead)."""
        if not (label and label.strip()):
            return
        label = label.strip()
        now = _now_utc()
        with get_journal_connection() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO strategy_labels (label, created_at) VALUES (?, ?)",
                (label, now),
            )

    def get_strategy_label_suggestions(self, prefix: str, limit: int = 10) -> List[str]:
        """Return existing labels that start with prefix (case-insensitive)."""
        if not prefix or not prefix.strip():
            return []
        p = prefix.strip().lower() + "%"
        with get_journal_connection() as conn:
            rows = conn.execute(
                "SELECT label FROM strategy_labels WHERE LOWER(label) LIKE ? ORDER BY label LIMIT ?",
                (p, limit),
            ).fetchall()
        return [r["label"] for r in rows]

    def create_plan(
        self,
        planned_date: str,
        exchange: Optional[str],
        tradingsymbol: str,
        direction: str,
        planned_entry: float,
        planned_sl: float,
        planned_target: float,
        planned_lots: int = 1,
        qty_per_lot: int = 1,
        strategy_label: str = "",
        notes: str = "",
        mistakes: str = "",
        symbol_family: Optional[str] = None,
        trade_id: Optional[int] = None,
        stable_trade_id: Optional[str] = None,
        planned_rr: Optional[float] = None,
        planned_risk_rupees: Optional[float] = None,
        max_reward_rupees: Optional[float] = None,
        max_risk_rupees: Optional[float] = None,
        screenshot_path: Optional[str] = None,
        screenshot_added_at: Optional[str] = None,
    ) -> int:
        now = _now_utc()
        planned_qty = planned_lots * max(1, qty_per_lot)
        stid = (stable_trade_id or "").strip() or None
        if trade_id is not None and not stid:
            with get_journal_connection() as conn:
                r = conn.execute(
                    "SELECT stable_trade_id FROM trades WHERE id = ?",
                    (trade_id,),
                ).fetchone()
                if r and r["stable_trade_id"]:
                    stid = r["stable_trade_id"]
        with get_journal_connection() as conn:
            conn.execute(
                """
                INSERT INTO trade_plans (
                    trade_id, stable_trade_id, planned_date, symbol_family, exchange, tradingsymbol, direction,
                    planned_entry, planned_sl, planned_target, planned_qty,
                    planned_lots, qty_per_lot, planned_rr, planned_risk_rupees, max_reward_rupees, max_risk_rupees,
                    strategy, strategy_label, notes, mistakes, screenshot_path, screenshot_added_at,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trade_id,
                    stid,
                    planned_date,
                    symbol_family or "",
                    exchange or "",
                    tradingsymbol,
                    direction,
                    planned_entry,
                    planned_sl,
                    planned_target,
                    planned_qty,
                    planned_lots,
                    qty_per_lot,
                    planned_rr,
                    planned_risk_rupees,
                    max_reward_rupees,
                    max_risk_rupees,
                    strategy_label or "",
                    strategy_label or "",
                    notes,
                    mistakes,
                    screenshot_path,
                    screenshot_added_at,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT last_insert_rowid() AS id").fetchone()
            return row["id"]

    def update_plan(
        self,
        plan_id: int,
        *,
        planned_date: Optional[str] = None,
        exchange: Optional[str] = None,
        tradingsymbol: Optional[str] = None,
        direction: Optional[str] = None,
        planned_entry: Optional[float] = None,
        planned_sl: Optional[float] = None,
        planned_target: Optional[float] = None,
        planned_qty: Optional[int] = None,
        planned_lots: Optional[int] = None,
        qty_per_lot: Optional[int] = None,
        strategy: Optional[str] = None,
        strategy_label: Optional[str] = None,
        notes: Optional[str] = None,
        mistakes: Optional[str] = None,
        screenshot_path: Optional[str] = None,
        screenshot_added_at: Optional[str] = None,
        planned_rr: Optional[float] = None,
        planned_risk_rupees: Optional[float] = None,
        max_reward_rupees: Optional[float] = None,
        max_risk_rupees: Optional[float] = None,
    ) -> None:
        now = _now_utc()
        updates = ["updated_at = ?"]
        params: List = [now]
        if planned_date is not None:
            updates.append("planned_date = ?")
            params.append(planned_date)
        if exchange is not None:
            updates.append("exchange = ?")
            params.append(exchange)
        if tradingsymbol is not None:
            updates.append("tradingsymbol = ?")
            params.append(tradingsymbol)
        if direction is not None:
            updates.append("direction = ?")
            params.append(direction)
        if planned_entry is not None:
            updates.append("planned_entry = ?")
            params.append(planned_entry)
        if planned_sl is not None:
            updates.append("planned_sl = ?")
            params.append(planned_sl)
        if planned_target is not None:
            updates.append("planned_target = ?")
            params.append(planned_target)
        if planned_qty is not None:
            updates.append("planned_qty = ?")
            params.append(planned_qty)
        if planned_lots is not None:
            updates.append("planned_lots = ?")
            params.append(planned_lots)
        if qty_per_lot is not None:
            updates.append("qty_per_lot = ?")
            params.append(qty_per_lot)
        if strategy is not None:
            updates.append("strategy = ?")
            params.append(strategy)
        if strategy_label is not None:
            updates.append("strategy_label = ?")
            params.append(strategy_label)
        if notes is not None:
            updates.append("notes = ?")
            params.append(notes)
        if mistakes is not None:
            updates.append("mistakes = ?")
            params.append(mistakes)
        if screenshot_path is not None:
            updates.append("screenshot_path = ?")
            params.append(screenshot_path)
        if screenshot_added_at is not None:
            updates.append("screenshot_added_at = ?")
            params.append(screenshot_added_at)
        if planned_rr is not None:
            updates.append("planned_rr = ?")
            params.append(planned_rr)
        if planned_risk_rupees is not None:
            updates.append("planned_risk_rupees = ?")
            params.append(planned_risk_rupees)
        if max_reward_rupees is not None:
            updates.append("max_reward_rupees = ?")
            params.append(max_reward_rupees)
        if max_risk_rupees is not None:
            updates.append("max_risk_rupees = ?")
            params.append(max_risk_rupees)
        params.append(plan_id)
        with get_journal_connection() as conn:
            conn.execute(
                f"UPDATE trade_plans SET {', '.join(updates)} WHERE id = ?",
                params,
            )

    def update_plan_trade_link(
        self,
        plan_id: int,
        *,
        trade_id: Optional[int] = None,
        stable_trade_id: Optional[str] = None,
    ) -> None:
        """Attach plan to trade; fills stable_trade_id from trades when trade_id set."""
        now = _now_utc()
        stid = (stable_trade_id or "").strip() or None
        with get_journal_connection() as conn:
            if trade_id is not None and not stid:
                r = conn.execute(
                    "SELECT stable_trade_id FROM trades WHERE id = ?",
                    (trade_id,),
                ).fetchone()
                if r and r["stable_trade_id"]:
                    stid = r["stable_trade_id"]
            conn.execute(
                "UPDATE trade_plans SET trade_id = ?, stable_trade_id = ?, updated_at = ? WHERE id = ?",
                (trade_id, stid, now, plan_id),
            )

    def delete_plan(self, plan_id: int) -> None:
        with get_journal_connection() as conn:
            conn.execute("DELETE FROM trade_plans WHERE id = ?", (plan_id,))

    def get_plans(
        self,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
        limit: int = 500,
    ) -> List[TradePlanRow]:
        """Plans in date range. Ordered by planned_date desc."""
        with get_journal_connection() as conn:
            q = "SELECT * FROM trade_plans WHERE 1=1"
            params: List = []
            if from_date:
                q += " AND date(planned_date) >= date(?)"
                params.append(from_date)
            if to_date:
                q += " AND date(planned_date) <= date(?)"
                params.append(to_date)
            q += " ORDER BY planned_date DESC, id DESC LIMIT ?"
            params.append(limit)
            rows = conn.execute(q, params).fetchall()
        return [_row_to_plan(r) for r in rows]

    def get_plan_by_id(self, plan_id: int) -> Optional[TradePlanRow]:
        with get_journal_connection() as conn:
            row = conn.execute("SELECT * FROM trade_plans WHERE id = ?", (plan_id,)).fetchone()
            return _row_to_plan(row) if row else None

    def get_plans_by_trade_ids(self, trade_ids: List[int]) -> Dict[int, TradePlanRow]:
        """Return plan by trade_id (first plan per trade if multiple). For R enrichment."""
        if not trade_ids:
            return {}
        out: Dict[int, TradePlanRow] = {}
        with get_journal_connection() as conn:
            placeholders = ",".join("?" * len(trade_ids))
            rows = conn.execute(
                f"SELECT * FROM trade_plans WHERE trade_id IN ({placeholders}) ORDER BY id ASC",
                trade_ids,
            ).fetchall()
        for r in rows:
            tid = r["trade_id"]
            if tid is not None and tid not in out:
                out[int(tid)] = _row_to_plan(r)
        return out

    def get_plans_by_stable_trade_ids(self, stable_ids: List[str]) -> Dict[str, TradePlanRow]:
        """First plan per stable_trade_id (for enrichment when trade_id stale)."""
        stable_ids = [s for s in stable_ids if (s or "").strip()]
        if not stable_ids:
            return {}
        out: Dict[str, TradePlanRow] = {}
        with get_journal_connection() as conn:
            placeholders = ",".join("?" * len(stable_ids))
            rows = conn.execute(
                f"SELECT * FROM trade_plans WHERE stable_trade_id IN ({placeholders}) ORDER BY id ASC",
                stable_ids,
            ).fetchall()
        for r in rows:
            sid = r["stable_trade_id"]
            if sid and sid not in out:
                out[str(sid)] = _row_to_plan(r)
        return out


def _row_to_execution(r) -> ExecutionRow:
    return ExecutionRow(
        id=r["id"],
        order_id=r["order_id"],
        exchange_timestamp=r["exchange_timestamp"],
        tradingsymbol=r["tradingsymbol"],
        exchange=r["exchange"],
        instrument_type=r["instrument_type"] or None,
        transaction_type=r["transaction_type"],
        quantity=r["quantity"],
        price=r["price"],
        product=r["product"],
        segment=r["segment"],
        source=r["source"],
        created_at=r["created_at"],
        ingestion_batch_id=r["ingestion_batch_id"] if "ingestion_batch_id" in r.keys() and r["ingestion_batch_id"] is not None else None,
    )


def _row_to_trade(r) -> TradeRow:
    def _get(k: str, default: Optional[Any] = None) -> Any:
        try:
            return r[k] if r[k] is not None else default
        except (KeyError, TypeError):
            return default
    return TradeRow(
        id=r["id"],
        tradingsymbol=r["tradingsymbol"],
        exchange=r["exchange"],
        product=r["product"],
        direction=r["direction"],
        entry_time=r["entry_time"],
        exit_time=r["exit_time"],
        status=r["status"],
        net_quantity=r["net_quantity"],
        total_entry_qty=r["total_entry_qty"],
        total_exit_qty=r["total_exit_qty"],
        avg_entry_price=r["avg_entry_price"],
        avg_exit_price=r["avg_exit_price"],
        realized_pnl=r["realized_pnl"],
        created_at=r["created_at"],
        updated_at=r["updated_at"],
        computed_expiry_date=_get("computed_expiry_date"),
        expiry_parse_type=_get("expiry_parse_type"),
        closed_reason=_get("closed_reason"),
        closed_at=_get("closed_at"),
        expiry_date=_get("expiry_date"),
        instrument_type=_get("instrument_type"),
        segment=_get("segment"),
        lot_size=_get("lot_size") if _get("lot_size") is not None else None,
        close_source=_get("close_source"),
        closed_by_system=bool(_get("closed_by_system")),
        is_expiry_closed=bool(_get("is_expiry_closed")),
        recon_status=_get("recon_status"),
        recon_notes=_get("recon_notes"),
        stable_trade_id=_get("stable_trade_id"),
    )


def _row_to_plan(r) -> TradePlanRow:
    def _get(k, default=None):
        try:
            v = r[k]
            return default if v is None else v
        except (KeyError, IndexError, TypeError):
            return default
    planned_qty = _get("planned_qty", 1)
    planned_lots = _get("planned_lots") or planned_qty or 1
    qty_per_lot = _get("qty_per_lot") or 1
    strategy_label = _get("strategy_label") or _get("strategy") or ""
    return TradePlanRow(
        id=r["id"],
        trade_id=_get("trade_id"),
        planned_date=r["planned_date"],
        symbol_family=_get("symbol_family") or None,
        exchange=_get("exchange") or None,
        tradingsymbol=r["tradingsymbol"],
        direction=r["direction"],
        planned_entry=r["planned_entry"],
        planned_sl=r["planned_sl"],
        planned_target=r["planned_target"],
        planned_qty=planned_qty,
        planned_lots=planned_lots,
        qty_per_lot=qty_per_lot,
        planned_rr=_get("planned_rr"),
        planned_risk_rupees=_get("planned_risk_rupees"),
        max_reward_rupees=_get("max_reward_rupees"),
        max_risk_rupees=_get("max_risk_rupees"),
        strategy=_get("strategy") or "",
        strategy_label=strategy_label,
        notes=_get("notes") or "",
        mistakes=_get("mistakes") or "",
        screenshot_path=_get("screenshot_path"),
        screenshot_added_at=_get("screenshot_added_at"),
        created_at=r["created_at"],
        updated_at=r["updated_at"],
        stable_trade_id=_get("stable_trade_id"),
    )
