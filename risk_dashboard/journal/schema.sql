-- Journal module schema (SQLite). Applied via db.py CREATE TABLE IF NOT EXISTS.

-- Raw executions (ground truth, immutable).
-- Dedup: migration adds trade_id + partial unique indexes (trade_id-first when present).
-- Base schema uses legacy UNIQUE; migration replaces with trade_id-aware indexes.
CREATE TABLE IF NOT EXISTS executions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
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
    created_at TEXT NOT NULL,
    UNIQUE(order_id, exchange_timestamp, transaction_type, quantity, price)
);

CREATE INDEX IF NOT EXISTS idx_executions_exchange_ts ON executions(exchange, tradingsymbol, product, exchange_timestamp);

-- Grouped logical trades
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tradingsymbol TEXT NOT NULL,
    exchange TEXT NOT NULL,
    product TEXT NOT NULL,
    direction TEXT NOT NULL,
    entry_time TEXT NOT NULL,
    exit_time TEXT,
    status TEXT NOT NULL,
    net_quantity INTEGER NOT NULL,
    total_entry_qty INTEGER NOT NULL,
    total_exit_qty INTEGER NOT NULL,
    avg_entry_price REAL NOT NULL,
    avg_exit_price REAL NOT NULL,
    realized_pnl REAL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(exchange, tradingsymbol, product, entry_time)
);

CREATE INDEX IF NOT EXISTS idx_trades_entry_time ON trades(entry_time);
CREATE INDEX IF NOT EXISTS idx_trades_status ON trades(status);

-- Strategy labels (unique, for typeahead suggestions)
CREATE TABLE IF NOT EXISTS strategy_labels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

-- Manual trade plans + journal notes (Phase 4: lots/qty_per_lot, strategy_label, computed risk/reward)
CREATE TABLE IF NOT EXISTS trade_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_id INTEGER,
    planned_date TEXT NOT NULL,
    symbol_family TEXT,
    exchange TEXT,
    tradingsymbol TEXT NOT NULL,
    direction TEXT NOT NULL,
    planned_entry REAL NOT NULL,
    planned_sl REAL NOT NULL,
    planned_target REAL NOT NULL,
    planned_qty INTEGER DEFAULT 1,
    planned_lots INTEGER DEFAULT 1,
    qty_per_lot INTEGER DEFAULT 1,
    planned_rr REAL,
    planned_risk_rupees REAL,
    max_reward_rupees REAL,
    max_risk_rupees REAL,
    strategy TEXT,
    strategy_label TEXT,
    notes TEXT,
    mistakes TEXT,
    screenshot_path TEXT,
    screenshot_added_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (trade_id) REFERENCES trades(id)
);

CREATE INDEX IF NOT EXISTS idx_trade_plans_planned_date ON trade_plans(planned_date);

-- Optional link plan <-> trade
CREATE TABLE IF NOT EXISTS plan_to_trade_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id INTEGER NOT NULL,
    trade_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (plan_id) REFERENCES trade_plans(id),
    FOREIGN KEY (trade_id) REFERENCES trades(id)
);
