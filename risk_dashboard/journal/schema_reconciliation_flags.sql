-- Suspicious Reconciliation Detection: flags for broker vs journal mismatches.
-- Detection-only; does not auto-fix. Flags auto-resolve when state matches.

CREATE TABLE IF NOT EXISTS reconciliation_flags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    flag_type TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'HIGH',
    status TEXT NOT NULL DEFAULT 'OPEN',
    exchange TEXT NOT NULL,
    tradingsymbol TEXT NOT NULL,
    product TEXT,
    broker_quantity INTEGER,
    journal_quantity INTEGER,
    broker_direction TEXT,
    journal_direction TEXT,
    source_trade_ids_json TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    resolved_at TEXT,
    occurrence_count INTEGER NOT NULL DEFAULT 1,
    notes TEXT,
    broker_snapshot_json TEXT,
    journal_snapshot_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_recon_flags_status ON reconciliation_flags(status);
CREATE INDEX IF NOT EXISTS idx_recon_flags_key ON reconciliation_flags(flag_type, exchange, tradingsymbol, COALESCE(product, ''));
