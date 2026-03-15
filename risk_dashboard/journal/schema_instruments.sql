-- Instrument master and expiry reconciliation (Kite Connect v3 instruments dump).
-- Applied via db.py migrations.

-- Current instrument master (latest sync)
CREATE TABLE IF NOT EXISTS instrument_master_current (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exchange TEXT NOT NULL,
    tradingsymbol TEXT NOT NULL,
    instrument_token INTEGER,
    name TEXT,
    segment TEXT,
    instrument_type TEXT,
    expiry TEXT,
    strike REAL,
    tick_size REAL,
    lot_size INTEGER,
    last_synced_at TEXT NOT NULL,
    is_active_in_latest_dump INTEGER NOT NULL DEFAULT 1,
    UNIQUE(exchange, tradingsymbol)
);

CREATE INDEX IF NOT EXISTS idx_instrument_master_exchange_symbol ON instrument_master_current(exchange, tradingsymbol);
CREATE INDEX IF NOT EXISTS idx_instrument_master_expiry ON instrument_master_current(expiry) WHERE expiry IS NOT NULL AND expiry != '';

-- Lightweight history for audit/debug
CREATE TABLE IF NOT EXISTS instrument_master_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_date TEXT NOT NULL,
    exchange TEXT NOT NULL,
    tradingsymbol TEXT NOT NULL,
    instrument_token INTEGER,
    segment TEXT,
    instrument_type TEXT,
    expiry TEXT,
    lot_size INTEGER,
    strike REAL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_instrument_history_snapshot ON instrument_master_history(snapshot_date);
CREATE INDEX IF NOT EXISTS idx_instrument_history_lookup ON instrument_master_history(exchange, tradingsymbol, snapshot_date);

-- Sync job log
CREATE TABLE IF NOT EXISTS sync_job_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_name TEXT NOT NULL,
    run_started_at TEXT NOT NULL,
    run_completed_at TEXT,
    run_status TEXT NOT NULL,
    records_processed INTEGER,
    records_inserted INTEGER,
    records_updated INTEGER,
    errors_count INTEGER DEFAULT 0,
    temp_file_path TEXT,
    temp_file_deleted INTEGER,
    notes TEXT,
    created_at TEXT NOT NULL
);
