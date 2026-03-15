# P0 upgrade baseline — current system snapshot

**Purpose:** Precise snapshot before implementing stable trade identity, safe rebuild semantics, and ingestion lineage.  
**Rule:** No code was modified to produce this document. Sources: `schema.sql`, `db.py`, `schema_instruments.sql`, `schema_reconciliation_flags.sql`, `order_trade_builder.py`, `repository.py`, `sync_service.py`, `csv_import.py`.

---

## 1. Current DB Schema

SQLite database: **`data/journal.db`** (`risk_dashboard/journal/settings.py` → `JOURNAL_DB_PATH`).  
Init order: `schema.sql` runs first, then migrations in `db.py` (`_run_migrations`).  
**Note:** A **fresh** DB gets `executions` from `schema.sql` (with legacy `UNIQUE(order_id, …)`). After first migration, `executions` is recreated **without** that table-level UNIQUE; dedupe uses **partial unique indexes** instead.

---

### TABLE: executions

**After migration** (when column `trade_id` exists — see `db.py` `_MIGRATION_EXECUTIONS_TRADE_ID`):

| column | type | pk | unique | nullable | notes |
|--------|------|----|--------|----------|-------|
| id | INTEGER | YES (AUTOINCREMENT) | — | NO | PRIMARY KEY |
| trade_id | TEXT | — | YES (partial) | YES | Unique when NOT NULL — `idx_executions_trade_id` |
| order_id | TEXT | — | partial w/ legacy | NO | Part of `idx_executions_legacy_dedup` when trade_id IS NULL |
| exchange_timestamp | TEXT | — | partial w/ legacy | NO | ISO string; part of legacy dedup when trade_id NULL |
| tradingsymbol | TEXT | — | — | NO | |
| exchange | TEXT | — | — | NO | |
| instrument_type | TEXT | — | — | YES | |
| transaction_type | TEXT | — | partial w/ legacy | NO | BUY/SELL |
| quantity | INTEGER | — | partial w/ legacy | NO | |
| price | REAL | — | partial w/ legacy | NO | |
| product | TEXT | — | — | NO | |
| segment | TEXT | — | — | NO | |
| source | TEXT | — | — | NO | DEFAULT `'kite'` in base schema |
| created_at | TEXT | — | — | NO | Insert time (UTC ISO) |

**Primary key:** `id`

**Unique constraints (post-migration):**

- `CREATE UNIQUE INDEX idx_executions_trade_id ON executions(trade_id) WHERE trade_id IS NOT NULL`
- `CREATE UNIQUE INDEX idx_executions_legacy_dedup ON executions(order_id, exchange_timestamp, transaction_type, quantity, price) WHERE trade_id IS NULL`

**Indexes:**

- `idx_executions_exchange_ts ON (exchange, tradingsymbol, product, exchange_timestamp)`

**Foreign keys:** none

**Base schema.sql (pre-migration) also had:** `UNIQUE(order_id, exchange_timestamp, transaction_type, quantity, price)` on the table — **removed** when migration runs (table replaced).

---

**Executions field checklist**

| Question | Answer |
|----------|--------|
| `executions.trade_id` exists? | **Yes**, after migration (`db.py` runs when column missing). |
| `order_id`? | **Yes** |
| `exchange` / `product`? | **Yes** |
| Timestamps? | **Yes** — `exchange_timestamp` (event time), `created_at` (ingestion time) |

---

### TABLE: trades

Base (`schema.sql`) + **ALTER columns** from `db.py` (if missing):

| column | type | pk | unique | nullable | notes |
|--------|------|----|--------|----------|-------|
| id | INTEGER | YES (AUTOINCREMENT) | — | NO | PRIMARY KEY |
| tradingsymbol | TEXT | — | — | NO | |
| exchange | TEXT | — | composite | NO | UNIQUE with symbol, product, entry_time |
| product | TEXT | — | composite | NO | |
| direction | TEXT | — | — | NO | LONG / SHORT |
| entry_time | TEXT | — | composite | NO | |
| exit_time | TEXT | — | — | YES | |
| status | TEXT | — | — | NO | OPEN / CLOSED / … |
| net_quantity | INTEGER | — | — | NO | |
| total_entry_qty | INTEGER | — | — | NO | |
| total_exit_qty | INTEGER | — | — | NO | |
| avg_entry_price | REAL | — | — | NO | |
| avg_exit_price | REAL | — | — | NO | |
| realized_pnl | REAL | — | — | YES | |
| created_at | TEXT | — | — | NO | |
| updated_at | TEXT | — | — | NO | |
| entry_order_ids | TEXT | — | — | YES | migration |
| exit_order_ids | TEXT | — | — | YES | migration |
| computed_expiry_date | TEXT | — | — | YES | migration |
| expiry_parse_type | TEXT | — | — | YES | migration |
| closed_reason | TEXT | — | — | YES | migration |
| closed_at | TEXT | — | — | YES | migration |
| expiry_date | TEXT | — | — | YES | migration |
| instrument_type | TEXT | — | — | YES | migration |
| segment | TEXT | — | — | YES | migration |
| lot_size | INTEGER | — | — | YES | migration |
| close_source | TEXT | — | — | YES | migration |
| closed_by_system | INTEGER | — | — | YES | migration |
| is_expiry_closed | INTEGER | — | — | YES | migration |
| recon_status | TEXT | — | — | YES | migration |
| recon_notes | TEXT | — | — | YES | migration |
| exit_price_source | TEXT | — | — | YES | migration |
| estimated_exit_price | REAL | — | — | YES | migration |
| expiry_reconciled_at | TEXT | — | — | YES | migration |

**Primary key:** `id`

**Unique constraint:** `UNIQUE(exchange, tradingsymbol, product, entry_time)` — **yes, present** in `schema.sql`.

**Indexes:** `idx_trades_entry_time(entry_time)`, `idx_trades_status(status)`

**Foreign keys:** none on `trades` itself

---

### TABLE: trade_plans

| column | type | pk | unique | nullable | notes |
|--------|------|----|--------|----------|-------|
| id | INTEGER | YES | — | NO | |
| trade_id | INTEGER | — | — | YES | FK → trades(id) |
| planned_date | TEXT | — | — | NO | |
| symbol_family | TEXT | — | — | YES | |
| exchange | TEXT | — | — | YES | |
| tradingsymbol | TEXT | — | — | NO | |
| direction | TEXT | — | — | NO | |
| planned_entry | REAL | — | — | NO | |
| planned_sl | REAL | — | — | NO | |
| planned_target | REAL | — | — | NO | |
| planned_qty | INTEGER | — | — | YES | DEFAULT 1 |
| planned_lots | INTEGER | — | — | YES | migration DEFAULT 1 |
| qty_per_lot | INTEGER | — | — | YES | migration DEFAULT 1 |
| planned_rr | REAL | — | — | YES | |
| planned_risk_rupees | REAL | — | — | YES | migration |
| max_reward_rupees | REAL | — | — | YES | migration |
| max_risk_rupees | REAL | — | — | YES | base schema |
| strategy | TEXT | — | — | YES | |
| strategy_label | TEXT | — | — | YES | migration |
| notes | TEXT | — | — | YES | |
| mistakes | TEXT | — | — | YES | |
| screenshot_path | TEXT | — | — | YES | |
| screenshot_added_at | TEXT | — | — | YES | migration |
| created_at | TEXT | — | — | NO | |
| updated_at | TEXT | — | — | NO | |

**Primary key:** `id`

**Unique:** none (beyond PK)

**Indexes:** `idx_trade_plans_planned_date(planned_date)`

**Foreign keys:** `FOREIGN KEY (trade_id) REFERENCES trades(id)`

---

### TABLE: plan_to_trade_links

| column | type | pk | unique | nullable |
|--------|------|----|--------|----------|
| id | INTEGER | YES | — | NO |
| plan_id | INTEGER | — | — | NO | FK → trade_plans(id) |
| trade_id | INTEGER | — | — | NO | FK → trades(id) |
| created_at | TEXT | — | — | NO |

**Indexes:** none in schema

**Foreign keys:** plan_id → trade_plans(id); trade_id → trades(id)

---

### TABLE: reconciliation_flags

(`schema_reconciliation_flags.sql`)

| column | type | pk | unique | nullable |
|--------|------|----|--------|----------|
| id | INTEGER | YES | — | NO |
| flag_type | TEXT | — | — | NO |
| severity | TEXT | — | — | NO | DEFAULT 'HIGH' |
| status | TEXT | — | — | NO | DEFAULT 'OPEN' |
| exchange | TEXT | — | — | NO |
| tradingsymbol | TEXT | — | — | NO |
| product | TEXT | — | — | YES |
| broker_quantity | INTEGER | — | — | YES |
| journal_quantity | INTEGER | — | — | YES |
| broker_direction | TEXT | — | — | YES |
| journal_direction | TEXT | — | — | YES |
| source_trade_ids_json | TEXT | — | — | YES |
| first_seen_at | TEXT | — | — | NO |
| last_seen_at | TEXT | — | — | NO |
| resolved_at | TEXT | — | — | YES |
| occurrence_count | INTEGER | — | — | NO | DEFAULT 1 |
| notes | TEXT | — | — | YES |
| broker_snapshot_json | TEXT | — | — | YES |
| journal_snapshot_json | TEXT | — | — | YES |
| created_at | TEXT | — | — | NO |
| updated_at | TEXT | — | — | NO |

**Indexes:** `idx_recon_flags_status(status)`, `idx_recon_flags_key(flag_type, exchange, tradingsymbol, COALESCE(product,''))`

**Foreign keys:** none

---

### TABLE: instrument_master_current

(`schema_instruments.sql`)

| column | type | pk | unique | nullable |
|--------|------|----|--------|----------|
| id | INTEGER | YES | — | NO |
| exchange | TEXT | — | composite | NO |
| tradingsymbol | TEXT | — | composite | NO |
| instrument_token | INTEGER | — | — | YES |
| name | TEXT | — | — | YES |
| segment | TEXT | — | — | YES |
| instrument_type | TEXT | — | — | YES |
| expiry | TEXT | — | — | YES |
| strike | REAL | — | — | YES |
| tick_size | REAL | — | — | YES |
| lot_size | INTEGER | — | — | YES |
| last_synced_at | TEXT | — | — | NO |
| is_active_in_latest_dump | INTEGER | — | — | NO | DEFAULT 1 |

**UNIQUE(exchange, tradingsymbol)**

**Indexes:** exchange+symbol; partial on expiry

---

### TABLE: instrument_master_history

| column | type | pk | unique | nullable |
|--------|------|----|--------|----------|
| id | INTEGER | YES | — | NO |
| snapshot_date | TEXT | — | — | NO |
| exchange | TEXT | — | — | NO |
| tradingsymbol | TEXT | — | — | NO |
| instrument_token | INTEGER | — | — | YES |
| segment | TEXT | — | — | YES |
| instrument_type | TEXT | — | — | YES |
| expiry | TEXT | — | — | YES |
| lot_size | INTEGER | — | — | YES |
| strike | REAL | — | — | YES |
| created_at | TEXT | — | — | NO |

**Indexes:** snapshot_date; exchange, tradingsymbol, snapshot_date

**Foreign keys:** none

---

### TABLE: sync_job_log

| column | type | pk | unique | nullable |
|--------|------|----|--------|----------|
| id | INTEGER | YES | — | NO |
| job_name | TEXT | — | — | NO |
| run_started_at | TEXT | — | — | NO |
| run_completed_at | TEXT | — | — | YES |
| run_status | TEXT | — | — | NO |
| records_processed | INTEGER | — | — | YES |
| records_inserted | INTEGER | — | — | YES |
| records_updated | INTEGER | — | — | YES |
| errors_count | INTEGER | — | — | YES | DEFAULT 0 |
| temp_file_path | TEXT | — | — | YES |
| temp_file_deleted | INTEGER | — | — | YES |
| notes | TEXT | — | — | YES |
| created_at | TEXT | — | — | NO |

**Foreign keys:** none

---

## 2. Trade Builder Behavior

**File:** `risk_dashboard/journal/order_trade_builder.py`

### 2.1 Fields from executions used to build trades

Executions are exposed to the builder via `JournalRepository.get_executions_as_order_like_list()` (`repository.py`), which maps each execution to:

- `order_id`
- `tradingsymbol`
- `exchange_timestamp`
- `transaction_type` (BUY/SELL)
- `filled_quantity` ← execution `quantity`
- `average_price` ← execution `price`
- `exchange`
- `product`
- `status` → always `"COMPLETE"` for builder input

`preprocess_orders()` additionally requires non-empty symbol, BUY/SELL, qty > 0, valid price/timestamp. Builder does **not** use `source`, `execution_id`, `segment`, or `instrument_type` for grouping math (overlap filter uses source/execution_id elsewhere).

### 2.2 Grouping key

**`tradingsymbol` only.**  
`build_trades_from_orders()` groups with `by_symbol[o["tradingsymbol"]]`. All orders for one symbol are sorted by `exchange_timestamp` (then processed in one state machine). Exchange/product on each row still flow into the **open_trade** dict from the **current** order line when opening or flipping.

### 2.3 What opens a trade

When **`net_qty == 0`** before processing an order:

- **BUY** → open LONG: `net_qty = q`, new open_trade with entry side BUY.
- **SELL** → open SHORT: `net_qty = -q`, new open_trade with entry side SELL.

### 2.4 What closes a trade

When position is non-zero and an opposing fill reduces net to **zero** (full close of that leg), `_finalize_trade(..., close_time=ts)` runs → **CLOSED**.  
If stream ends with non-zero net, `_finalize_trade(..., close_time=None)` → **OPEN**.

### 2.5 Direction

- First open from flat: **LONG** if first fill is BUY, **SHORT** if first fill is SELL.
- Flips: when a fill closes the prior leg and **remaining qty** on that fill opens the opposite direction, new open_trade direction switches (LONG ↔ SHORT).

### 2.6 realized_pnl

In `_finalize_trade()` (`order_trade_builder.py`):

- `avg_entry = entry_value / entry_qty`, `avg_exit = exit_value / exit_qty` (when closing).
- **LONG:** `realized = (avg_exit - avg_entry) * exit_qty`
- **SHORT:** `realized = (avg_entry - avg_exit) * exit_qty`
- Rounded to 2 decimals when not None. OPEN → `realized_pnl = None`.

### 2.7 Partial exits

**Yes.** Closing uses `close_qty = min(q, net_qty)` (LONG) or `min(q, abs(net_qty))` (SHORT); partial exit updates exit sums; full zero net finalizes CLOSED trade.

### 2.8 Trade flips

**Yes.** If fill size exceeds amount needed to close, remainder opens opposite direction in the same iteration (new open_trade, same timestamp).

### 2.9 Scale-in entries

**Yes.** Same direction while position open adds to `entry_value_sum` / `entry_qty_sum` and appends `order_id` to entry_order_ids.

### 2.10 Columns inserted by `replace_trades_from_built()`

**File:** `repository.py` → `JournalRepository.replace_trades_from_built()`

**INSERT columns only (16):**

`tradingsymbol`, `exchange`, `product`, `direction`, `entry_time`, `exit_time`, `status`, `net_quantity`, `total_entry_qty`, `total_exit_qty`, `avg_entry_price`, `avg_exit_price`, `realized_pnl`, `entry_order_ids`, `exit_order_ids`, `created_at`, `updated_at`

**Not set on that INSERT:** all migrated trade columns (expiry, closed_reason, recon_*, etc.) — they default NULL until other code updates them.

---

## 3. Current Trade Identity Model

| Question | Answer |
|----------|--------|
| `trades.id` autoincrement PK? | **Yes** (`schema.sql`). |
| Natural / unique key on trades? | **UNIQUE(exchange, tradingsymbol, product, entry_time)** |
| Uniqueness columns | **exchange, tradingsymbol, product, entry_time** |
| UNIQUE present? | **Yes** in `schema.sql` |

**BuiltTrade.trade_id** in Python (`order_trade_builder._make_trade_id`) is SHA256 prefix of `tradingsymbol|open_time|direction` — **not** persisted on `trades` table by `replace_trades_from_built()`.

### A) When trades are rebuilt

`replace_trades_from_built()` runs `DELETE FROM trades` then INSERTs new rows. **New surrogate `id` values** every time.

### B) Plan linked to a trade

`trade_plans.trade_id` and `plan_to_trade_links.trade_id` store **integer FK to `trades.id`**.

### C) Rebuild again

After DELETE, old **trades.id** values **no longer exist**. Any plan still pointing at old id either:

- References a **missing** row (SQLite FK not enforced unless `PRAGMA foreign_keys=ON`), or
- Could **collide** with a **new** row that reused the same integer only if IDs were recreated in same order — **not guaranteed** to be the same logical trade.

**Conclusion:** Plans do **not** reliably point to the correct trade row after a full rebuild. Correctness is **not** preserved by current design.

---

## 4. Execution Ingestion Details

### 4.1 sync_service.py → `sync_executions_from_kite_orders()`

Calls `repo.upsert_execution()` with:

| Field | Source |
|-------|--------|
| order_id | `str(order.get("order_id"))` |
| exchange_timestamp | ISO from Kite timestamp |
| tradingsymbol | order |
| exchange | order, uppercased |
| transaction_type | order |
| quantity | filled_quantity or quantity |
| price | average_price or price |
| product | order or `"NRML"` |
| segment | `_segment_from_exchange(exchange)` |
| instrument_type | order |
| source | `"kite"` |
| trade_id | **not passed** → NULL |

### 4.2 csv_import.py → `import_executions_from_csv()`

Same `upsert_execution()` with:

| Field | Source |
|-------|--------|
| trade_id | CSV **trade_id** column if present |
| order_id | CSV or synthetic `csv_{i}` / suffixed for duplicate composite rows |
| exchange_timestamp | parsed from row |
| tradingsymbol | normalized (spaces stripped) |
| exchange | mapped (e.g. F&O → NFO) |
| transaction_type | BUY/SELL |
| quantity, price | CSV |
| product | CSV or NRML |
| segment | set to `exchange` |
| source | **`"csv_import"`** |

### 4.3 Duplicates prevented

`repository.upsert_execution()`: INSERT; on **sqlite3.IntegrityError** return False (no update).

- If **trade_id** set: unique per non-null **trade_id**.
- If **trade_id** NULL: unique per **(order_id, exchange_timestamp, transaction_type, quantity, price)**.

### 4.4 Same CSV imported twice

Second run: same rows → **IntegrityError** → skipped; `debug["skipped_duplicate"]` incremented. No duplicate execution rows.

### 4.5 executions columns present today

| Field | Present? |
|-------|------------|
| source | **Yes** |
| imported_at | **No** |
| file_name | **No** |
| batch_id | **No** |
| ingestion_job_id | **No** |

**Timestamp:** `exchange_timestamp` + `created_at` only.

---

## 5. Minimum Change Surface

Introducing **`stable_trade_id`** (persistent, same before/after rebuild) and **`ingestion_batch_id`** (lineage per import/sync).

### 5.1 Tables — schema changes (minimal)

| Table | Add columns | May become obsolete later (not required day 1) |
|-------|-------------|--------------------------------------------------|
| **trades** | `stable_trade_id TEXT UNIQUE NOT NULL` (or nullable during backfill) | — |
| **executions** | `ingestion_batch_id INTEGER` (FK optional) | — |
| **trade_plans** | `stable_trade_id TEXT` (nullable) OR keep trade_id + add stable link | `trade_id` alone insufficient across rebuilds |
| **plan_to_trade_links** | `stable_trade_id TEXT` optional | — |
| **ingestion_batches** (new) | `id PK`, `source`, `started_at`, `file_name` nullable, `notes` | — |

**reconciliation_flags.source_trade_ids_json** — may later store stable ids; not strictly required for P0 if flags are rebuilt from current trades.

**instrument_master_*, sync_job_log** — no change required for P0 trade identity/lineage.

**trade_expiry_candidates** (not in your list but exists) — references `trades.id`; any code using it breaks on DELETE; would need stable id or rebuild strategy — **surface** if expiry UI still used.

### 5.2 Code locations that would need updates (minimal list)

| Area | File / function |
|------|------------------|
| Persist stable id on write | `repository.replace_trades_from_built()` — INSERT must include `stable_trade_id` (from `BuiltTrade.trade_id` or agreed algorithm) |
| Builder already has | `order_trade_builder.BuiltTrade.trade_id` — wire to DB |
| Batch create + attach | `sync_service.sync_executions_from_kite_orders()` — create batch row; pass batch id into upsert |
| Batch create + attach | `csv_import.import_executions_from_csv()` — create batch row; pass batch id |
| Execution insert | `repository.upsert_execution()` — add `ingestion_batch_id` parameter + INSERT column |
| Plan link UX / storage | Any code setting `trade_plans.trade_id` / `plan_to_trade_links` — also set or resolve `stable_trade_id` |
| Analytics / repo reads | `repository.get_trades`, plan lookup by trade — optional join on `stable_trade_id` |
| Rebuild semantics | Either stop `DELETE FROM trades` or re-link plans after rebuild using `stable_trade_id` |
| DB init | `db.py` migrations or ALTER for new columns + `ingestion_batches` table |

### 5.3 Columns unlikely to be removed in minimal P0

- `trades.id` — keep as PK for FK compatibility during transition.
- `UNIQUE(exchange, tradingsymbol, product, entry_time)` — can coexist with `stable_trade_id` until rebuild strategy changes.

---

*End of baseline document.*
