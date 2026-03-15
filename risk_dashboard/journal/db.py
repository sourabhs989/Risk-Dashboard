"""
Journal DB: connection helper, schema init, and migrations.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Generator

from risk_dashboard.journal.settings import JOURNAL_DB_PATH

# Migration: add trade_id to executions, replace composite UNIQUE with trade_id-first dedup
_MIGRATION_EXECUTIONS_TRADE_ID = """
CREATE TABLE IF NOT EXISTS executions_new (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_id TEXT,
    order_id TEXT NOT NULL,
    exchange_timestamp TEXT NOT NULL,
    tradingsymbol TEXT NOT NULL,
    exchange TEXT NOT NULL,
    instrument_type TEXT,
    transaction_type TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    price REAL NOT NULL,
    product TEXT NOT NULL,
    segment TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'kite',
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_executions_trade_id ON executions_new(trade_id) WHERE trade_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_executions_legacy_dedup ON executions_new(order_id, exchange_timestamp, transaction_type, quantity, price) WHERE trade_id IS NULL;
INSERT INTO executions_new (id, trade_id, order_id, exchange_timestamp, tradingsymbol, exchange, instrument_type, transaction_type, quantity, price, product, segment, source, created_at)
SELECT id, NULL, order_id, exchange_timestamp, tradingsymbol, exchange, instrument_type, transaction_type, quantity, price, product, segment, source, created_at FROM executions;
DROP TABLE executions;
ALTER TABLE executions_new RENAME TO executions;
CREATE INDEX IF NOT EXISTS idx_executions_exchange_ts ON executions(exchange, tradingsymbol, product, exchange_timestamp);
"""


def _ensure_data_dir() -> None:
    JOURNAL_DB_PATH.parent.mkdir(parents=True, exist_ok=True)


def _init_schema(conn: sqlite3.Connection) -> None:
    schema_sql = (Path(__file__).parent / "schema.sql").read_text()
    conn.executescript(schema_sql)


def _column_exists(conn: sqlite3.Connection, table: str, column: str) -> bool:
    cur = conn.execute(f"PRAGMA table_info({table})")
    for row in cur.fetchall():
        if row[1] == column:
            return True
    return False


def _run_migrations(conn: sqlite3.Connection) -> None:
    """Add Phase 4 columns to trade_plans if missing; ensure strategy_labels exists."""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS strategy_labels (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            label TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL
        )"""
    )
    for col, sql_type in [
        ("planned_lots", "INTEGER DEFAULT 1"),
        ("qty_per_lot", "INTEGER DEFAULT 1"),
        ("strategy_label", "TEXT"),
        ("screenshot_added_at", "TEXT"),
        ("planned_risk_rupees", "REAL"),
        ("max_reward_rupees", "REAL"),
    ]:
        if not _column_exists(conn, "trade_plans", col):
            conn.execute(f"ALTER TABLE trade_plans ADD COLUMN {col} {sql_type}")

    for col, sql_type in [
        ("entry_order_ids", "TEXT"),
        ("exit_order_ids", "TEXT"),
        ("computed_expiry_date", "TEXT"),
        ("expiry_parse_type", "TEXT"),
        ("closed_reason", "TEXT"),
        ("closed_at", "TEXT"),
        ("expiry_date", "TEXT"),
        ("instrument_type", "TEXT"),
        ("segment", "TEXT"),
        ("lot_size", "INTEGER"),
        ("close_source", "TEXT"),
        ("closed_by_system", "INTEGER"),
        ("is_expiry_closed", "INTEGER"),
        ("recon_status", "TEXT"),
        ("recon_notes", "TEXT"),
        ("exit_price_source", "TEXT"),
        ("estimated_exit_price", "REAL"),
        ("expiry_reconciled_at", "TEXT"),
    ]:
        if not _column_exists(conn, "trades", col):
            conn.execute(f"ALTER TABLE trades ADD COLUMN {col} {sql_type}")

    # Executions: add trade_id and replace composite UNIQUE with trade_id-first dedup
    if not _column_exists(conn, "executions", "trade_id"):
        conn.executescript(_MIGRATION_EXECUTIONS_TRADE_ID)

    # Instrument master and sync job log (expiry-driven reconciliation)
    schema_instruments = Path(__file__).parent / "schema_instruments.sql"
    if schema_instruments.exists():
        conn.executescript(schema_instruments.read_text())

    # Suspicious reconciliation detection flags
    schema_recon = Path(__file__).parent / "schema_reconciliation_flags.sql"
    if schema_recon.exists():
        conn.executescript(schema_recon.read_text())

    # Legacy: trade_expiry_candidates (kept for backward compat; new flow uses is_expiry_closed)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS trade_expiry_candidates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trade_id INTEGER NOT NULL,
            computed_expiry_date TEXT NOT NULL,
            detected_at TEXT NOT NULL,
            reason TEXT NOT NULL,
            candidate_status TEXT NOT NULL DEFAULT 'PENDING',
            notes TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (trade_id) REFERENCES trades(id)
        )
    """)

    # --- P0: ingestion lineage + stable trade identity + plan linkage ---
    conn.execute("""
        CREATE TABLE IF NOT EXISTS ingestion_batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            started_at TEXT NOT NULL,
            completed_at TEXT,
            status TEXT NOT NULL,
            file_name TEXT,
            notes TEXT,
            created_at TEXT NOT NULL
        )
    """)
    if not _column_exists(conn, "trades", "stable_trade_id"):
        conn.execute("ALTER TABLE trades ADD COLUMN stable_trade_id TEXT")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_trades_stable_trade_id ON trades(stable_trade_id) WHERE stable_trade_id IS NOT NULL"
    )
    if not _column_exists(conn, "executions", "ingestion_batch_id"):
        conn.execute("ALTER TABLE executions ADD COLUMN ingestion_batch_id INTEGER")
    if not _column_exists(conn, "trade_plans", "stable_trade_id"):
        conn.execute("ALTER TABLE trade_plans ADD COLUMN stable_trade_id TEXT")
    if not _column_exists(conn, "plan_to_trade_links", "stable_trade_id"):
        conn.execute("ALTER TABLE plan_to_trade_links ADD COLUMN stable_trade_id TEXT")


def init_journal_db() -> None:
    """Create data dir, DB file, tables if not present, and run migrations."""
    _ensure_data_dir()
    conn = sqlite3.connect(str(JOURNAL_DB_PATH))
    try:
        _init_schema(conn)
        _run_migrations(conn)
        conn.commit()
    finally:
        conn.close()


@contextmanager
def get_journal_connection() -> Generator[sqlite3.Connection, None, None]:
    """Context manager for journal DB connection. Commits on success, rolls back on exception."""
    _ensure_data_dir()
    conn = sqlite3.connect(str(JOURNAL_DB_PATH))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
