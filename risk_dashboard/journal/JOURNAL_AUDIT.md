# Journal Feature – End-to-End Audit (No Code Changes)

## A. One-paragraph summary of how Journal works today

The Journal is an internal **ledger of trades** derived from **Kite order history**, not from live broker positions. The V2 app exposes a **Journal** tab that calls `render_journal_v2()`. On dashboard load or when the user clicks Refresh, **Kite orders** (last 2 days) are synced into the **executions** table (one row per filled order, idempotent). Then **trades** are **rebuilt from scratch** by grouping executions per symbol in time order and applying net-quantity logic: when net goes 0→nonzero a trade **opens**, when nonzero→0 it **closes**. The resulting list **replaces** the entire **trades** table (DELETE + INSERT). So the **source of truth for Open vs Closed** is this **derived state from orders**: a trade is **OPEN** if there is no closing execution that brings net to zero, and **CLOSED** when such a close exists. A separate **expiry reconciliation** step runs when the Journal tab is rendered: it finds trades that are still OPEN in the DB, past contract expiry, with no exit in the ledger and symbol not in **Kite positions**, and flags them as **PENDING_EXPIRED**; the user can then **“Mark closed”** to set them to **CLOSED** with reason EXPIRED. Trades whose position key is in **deleted_positions** are excluded from the Journal list. The UI shows **Summary** cards (from closed trades in the filter range), **Open trades** (OPEN + PENDING_EXPIRED) with Delete and “✓ Close” for expired candidates, and **Closed trades** in a paginated table, with optional **Plans** tab reusing the v1 plans UI.

---

## B. Full end-to-end walkthrough (numbered steps, very detailed)

### 1) Entry points and what renders the Journal

- **V2 app** (`risk_dashboard/ui/app_v2.py`): Top-level tabs are created with `st.tabs(["Control Center", "Journal", "Performance", "Settings"])`. The **Journal** tab is the second tab. When that tab is selected, the block `with tab_journal:` runs, which does:
  - `from risk_dashboard.ui.v2.journal_v2 import render_journal_v2`
  - `render_journal_v2()`
- So the **single function that renders the Journal** in the main V2 dashboard is **`render_journal_v2`** in **`risk_dashboard/ui/v2/journal_v2.py`** (starts at line 247).
- **Legacy entry**: `risk_dashboard/ui/app_streamlit.py` uses `render_journal_page` from `risk_dashboard/ui/pages/journal.py` for a different (v1) Journal page. This audit focuses on the V2 Journal used from `app_v2.py`.

### 2) When does broker data get into the app?

- **Dashboard-level sync** is triggered:
  - When the user clicks the **Refresh** button in the top bar of the V2 app (`app_v2.py`): it calls `run_dashboard_trade_sync(kite)` and then `st.rerun()`.
  - The sync is **not** automatically triggered when the user merely opens the Journal tab; the Journal reads whatever is already in the DB from the last refresh (or from a previous session).
- **`run_dashboard_trade_sync`** (`risk_dashboard/journal/dashboard_sync.py`):
  1. Calls `init_journal_db()` (ensures DB and tables exist).
  2. Calls `get_orders(kite)` (Kite Connect **orders** API – see Section 2 below).
  3. Calls `sync_executions_from_kite_orders(orders)` to upsert into **executions**.
  4. Calls `rebuild_trades_from_executions()` which **replaces all rows in the trades table** with the result of the order→trade builder.
  5. Calls `invalidate_journal_analytics_cache()` so the next Journal load refetches from DB.

So **trades are created/updated only when**:
- The user clicks **Refresh** (or otherwise triggers `run_dashboard_trade_sync`), or
- The user imports executions from CSV/XLSX (v1 flow) and then rebuilds, or
- Any other code path that calls `sync_executions_from_kite_orders` and/or `rebuild_trades_from_executions`.

The Journal tab **never** creates trades by itself; it only **reads** trades and runs **expiry detection** (which can **update** existing trades to PENDING_EXPIRED and insert into **trade_expiry_candidates**).

### 3) User actions and session state in Journal V2

- **Filters (stored in `st.session_state`):**
  - **Date range**: `journal_v2_date_from`, `journal_v2_date_to`, `journal_v2_preset` (THIS_WEEK / THIS_MONTH / THIS_YEAR / CUSTOM). Set by the date-range widget; changing them triggers `st.rerun()`.
  - **Symbol**: `journal_v2_symbol` (text search; applied as LIKE %value% in DB).
  - **Status**: `journal_v2_status` — "All", "Open", or "Closed"; drives `status_filter` passed to the analytics layer (None, "OPEN", or "CLOSED").
  - **Pagination**: `journal_v2_page` (page index for Closed trades table; reset to 0 when filters change).
- **Modal/action state (no query params):**
  - `journal_mark_closed`: `(trade_id, candidate_id)` when user clicked “✓ Close” for an expired candidate; triggers the “Mark as closed (expired)” dialog.
  - `journal_delete_key`: position_key when user clicked the delete (trash) button on an open trade; triggers the “Remove trade from system” dialog.
- **Expiry helper state:**
  - `journal_expiry_positions`: cached result of **Kite positions** API for the current run (used so we don’t call Kite twice). Cleared after a successful “Mark closed”.
- **User actions:**
  - **Date range**: open popover, pick preset or custom range → `_set_date_range` and `st.rerun()`.
  - **Symbol**: type in text box → on change, session state updated and `st.rerun()`.
  - **Status**: select "All" / "Open" / "Closed" → same.
  - **Reset**: button sets date to THIS_MONTH, symbol to "", status to "All", page to 0 and reruns.
  - **✓ Close** (only for PENDING_EXPIRED rows): sets `journal_mark_closed` and reruns; next run shows confirmation dialog; “Yes, mark as closed” calls `confirm_close_expired_trade`, invalidates cache, clears state, reruns.
  - **Delete (trash)** on an open trade: sets `journal_delete_key` and reruns; confirmation dialog; “Remove from system” calls `add_deleted_position(position_key)` and reruns.
  - **Closed trades**: “← Prev” / “Next →” change `journal_v2_page` and rerun.
- **Tabs:** **Trades** and **Plans**. Plans tab content is rendered by **`_render_plans_tab(repo)`** imported from **`risk_dashboard/ui/pages/journal.py`** (v1 Journal). So “Planned trades” and “Draft plans” are the same logic as v1.

There is **no** sort toggle, export button, or tags filter in the Journal V2 UI. Strategy filter is passed to analytics but **ignored** in the repository (no strategy column on trades).

### 4) Data sources – Broker and internal

- **Broker (Kite Connect):**
  - **Orders**: `kite.orders()` — called by `get_orders(kite)` in `risk_dashboard/broker/kite_client.py` (line 80–87). Returns the list of orders. Used by **dashboard_sync** to feed `sync_executions_from_kite_orders`. No other Kite API is called for the **sync** path.
  - **Positions**: `kite.positions()` — called only from the **Journal V2** UI via `_get_positions_for_expiry()` in `journal_v2.py`: it calls `get_positions(kite)` to get current broker positions. That result is used **only** for expiry reconciliation (to get the set of symbols that are still open at the broker). So **positions** are not the source of truth for the Journal list; they are only used to decide “this symbol is no longer in broker, and we have an OPEN trade with no exit → candidate for PENDING_EXPIRED”.
- **Internal sources for the Journal list:**
  - **executions** table: raw fills (one row per order fill from Kite or CSV). Not read directly by the Journal UI; used only as input to the trade builder.
  - **trades** table: the only table the Journal UI reads for the list of open/closed trades (via `get_trades` → `fetch_trades` → `get_enriched_trades_and_summary`).
  - **trade_plans** (and plan-related tables): used for R enrichment (plan risk, SL, etc.) and for the **Plans** tab.
  - **trade_expiry_candidates**: read to show “✓ Close” for PENDING_EXPIRED trades (pending list and mapping trade_id → candidate_id).
  - **deleted_position_keys** (in `~/.kite/risk_dashboard.db`): set of position keys the user has deleted; any trade whose position key matches (product-agnostic) is **excluded** from the Journal list (filtered in `repository.get_trades` after the DB query).

**Source of truth for Open vs Closed:** The **trades** table. Rows are **replaced** by the outcome of **order_trade_builder** when `rebuild_trades_from_executions()` runs. So the **canonical** definition is: whatever the builder wrote. The builder sets **status = "OPEN"** when there is remaining net quantity and **status = "CLOSED"** when net quantity is zero (see Section C). **PENDING_EXPIRED** and **CLOSED** with **closed_reason=EXPIRED** are **only** set by the **expiry reconciliation** code (and are **overwritten** on the next full rebuild; see “Known edge cases” below).

### 5) Data model and database schema

- **Database:** SQLite.
- **DB file:** `risk_dashboard/journal/settings.py` defines `JOURNAL_DB_PATH = _data_dir() / "journal.db"` where `_data_dir()` is `project_root / "data"` (so typically `.../data/journal.db`).
- **Connection:** `risk_dashboard/journal/db.py` — `get_journal_connection()` is a context manager that yields a `sqlite3.Connection` with `row_factory = sqlite3.Row`, commits on success, rolls back on exception. No separate engine; direct SQLite.
- **Initialization:** `init_journal_db()` in `db.py` creates the data dir, connects, runs `_init_schema(conn)` (executes `schema.sql`), runs `_run_migrations(conn)` (adds missing columns and the `trade_expiry_candidates` table), commits, closes.

**Tables relevant to Journal:**

**executions**
- Purpose: Immutable raw fills (from Kite sync or CSV import).
- Columns: `id` (PK AUTOINCREMENT), `order_id`, `exchange_timestamp`, `tradingsymbol`, `exchange`, `instrument_type`, `transaction_type`, `quantity`, `price`, `product`, `segment`, `source`, `created_at`.
- Constraints: `UNIQUE(order_id, exchange_timestamp, transaction_type, quantity, price)` — duplicate inserts are ignored (idempotent).
- Index: `idx_executions_exchange_ts ON (exchange, tradingsymbol, product, exchange_timestamp)`.
- No foreign keys.

**trades**
- Purpose: Grouped logical trades (one row per “open” or “closed” trade from the builder or from grouping).
- Columns: `id` (PK), `tradingsymbol`, `exchange`, `product`, `direction`, `entry_time`, `exit_time`, `status`, `net_quantity`, `total_entry_qty`, `total_exit_qty`, `avg_entry_price`, `avg_exit_price`, `realized_pnl`, `created_at`, `updated_at`; plus migrations: `entry_order_ids`, `exit_order_ids`, `computed_expiry_date`, `expiry_parse_type`, `closed_reason`, `closed_at`.
- Constraints: `UNIQUE(exchange, tradingsymbol, product, entry_time)`.
- Indexes: `idx_trades_entry_time`, `idx_trades_status`.
- Status values in code: **OPEN**, **PENDING_EXPIRED**, **CLOSED**. The builder only emits OPEN or CLOSED; PENDING_EXPIRED and closed_reason (e.g. EXPIRED) are set by expiry reconciliation.
- No foreign keys to other tables.

**trade_expiry_candidates**
- Purpose: Track “this trade was detected as expired and is pending user confirm”.
- Columns: `id` (PK), `trade_id` (FK to trades.id), `computed_expiry_date`, `detected_at`, `reason`, `candidate_status`, `notes`, `created_at`, `updated_at`.
- candidate_status: PENDING | CONFIRMED | DISMISSED.

**trade_plans**
- Purpose: Manual plans and journal notes; linked to trades via optional `trade_id`.
- Columns include: id, trade_id (FK trades.id), planned_date, tradingsymbol, direction, planned_entry, planned_sl, planned_target, planned_lots, qty_per_lot, strategy_label, notes, etc.
- Index: `idx_trade_plans_planned_date`.

**strategy_labels**, **plan_to_trade_links**: used by plans feature; not directly used for Open/Closed logic.

**deleted_position_keys** (in a **different** DB: `~/.kite/risk_dashboard.db`, in `risk_dashboard/storage/deleted_positions.py`):
- Columns: `position_key` (PK), `deleted_at_utc`.
- Used to exclude deleted positions from Journal (and Control Center).

### 6) How trades are CREATED / STORED

- **Trigger:** Trades are created/updated only when:
  1. **Sync path:** User (or app) triggers refresh → `run_dashboard_trade_sync` → `sync_executions_from_kite_orders` (writes **executions**) → `rebuild_trades_from_executions` (reads executions, runs **order_trade_builder**, then **replace_trades_from_built**).
  2. **CSV import (v1):** User uploads CSV/XLSX in the v1 Journal flow; `import_executions_from_csv` (or similar) upserts into **executions**; then a rebuild (e.g. `rebuild_trades_from_executions`) is typically run so **trades** are regenerated.
- **Preprocessing before insert (executions):**
  - **Kite:** In `sync_service.sync_executions_from_kite_orders`: only orders with `status` in `COMPLETE_STATUSES` (COMPLETE, FILLED), within `days_back` (SYNC_DAYS_BACK = 2), with `filled_quantity` > 0. Each order becomes **one execution row** (one fill per order at `average_price`). Timestamp normalized to ISO; exchange/segment/product from order. **Deduplication:** `repo.upsert_execution(...)` — insert fails on UNIQUE violation (order_id, exchange_timestamp, transaction_type, quantity, price) and is ignored. So same order re-synced does not create a second execution.
  - **CSV:** Column mapping and date/time parsing (see `csv_import.py`); multiple possible column names for order_id, timestamp, symbol, side, qty, price, etc. Same `upsert_execution` for each row → same dedupe by (order_id, exchange_timestamp, transaction_type, quantity, price).
- **How trades are built from executions:**
  - **Entry point:** `rebuild_trades_from_executions()` in `trade_service.py` loads `repo.get_executions_as_order_like_list(from_date, to_date)` (all executions in range as order-like dicts with status COMPLETE) and calls **`build_trades_from_orders(order_like)`** in **`order_trade_builder.py`**.
  - **Builder:** Groups by **tradingsymbol** only (not by exchange+product). For each symbol, orders are sorted by `exchange_timestamp` ascending. Net quantity is updated: BUY +q, SELL -q. When net goes 0→nonzero, a new “open trade” is started (direction LONG if net>0, SHORT if net<0). When net goes nonzero→0, that trade is **finalized as CLOSED** (close_time set, realized_pnl computed). If at the end of the list net is still nonzero, one **OPEN** trade is emitted. Scale-in and scale-out and flips (long→short in one symbol) are supported by the same net-qty state machine. Partial fills: each execution is one “order” with filled_quantity and average_price; no further aggregation per order (one execution = one fill at one price).
  - **Computed fields in builder:** open_time, close_time (or None for OPEN), qty_opened, qty_closed, avg_entry_price, avg_exit_price, realized_pnl (for CLOSED), entry_order_ids, exit_order_ids, net_quantity, status (OPEN or CLOSED).
  - **Dedupe before insert:** In `replace_trades_from_built`, trades are deduped by `(exchange, tradingsymbol, product, open_time)` so the same logical trade is not inserted twice.
  - **Delete filter:** Before replace, trades whose position key is in **deleted_position_keys** (product-agnostic match) are **removed** from the built list, so they are **not** re-inserted. So “deleted” positions stay hidden after a rebuild.
  - **Replace:** `conn.execute("DELETE FROM trades")` then one `INSERT` per built trade. **Only** the columns provided by the builder are set: tradingsymbol, exchange, product, direction, entry_time, exit_time, status, net_quantity, total_entry_qty, total_exit_qty, avg_entry_price, avg_exit_price, realized_pnl, entry_order_ids, exit_order_ids, created_at, updated_at. **Not** set on insert: computed_expiry_date, expiry_parse_type, closed_reason, closed_at. So after a full rebuild, every trade has NULL for those and status is only OPEN or CLOSED from the builder.
- **Partial fills:** Each execution row is one fill. The builder does not merge multiple fills of the same order into one row; it processes each fill in time order. So partial fills are naturally multiple executions and contribute to net qty and to entry/exit sums.
- **Multi-leg:** Not modeled as a single “trade” with multiple legs. Each symbol is independent; net qty is per tradingsymbol.
- **On app restart:** No automatic re-import or resync. The app reads whatever is in the DB. The user must click Refresh (or run sync elsewhere) to pull new orders and rebuild trades.

### 7) What defines OPEN vs CLOSED in code (the most important part)

- **In the order_trade_builder** (`order_trade_builder.py`, `_finalize_trade`):
  - If `close_time is not None` → status **CLOSED**, net_qty = 0, realized_pnl computed from avg_exit/avg_entry and exit_qty.
  - Else if `net_qty == 0` → status **CLOSED**, realized_pnl computed.
  - Else → status **OPEN**, realized_pnl = None.
- So in the **builder**, the only rule is: **CLOSED** when the position for that symbol has been fully closed (net zero) by executions; **OPEN** when net is nonzero.

- **In the repository** (`repository.py`, `get_trades`):
  - When `status` filter is `"OPEN"`, the query uses `status IN ('OPEN', 'PENDING_EXPIRED')` so both appear in “open” lists.
  - When filter is `"CLOSED"`, the query uses `status = 'CLOSED'`.

- **In the UI** (`journal_v2.py`):
  - **Open trades** list: `open_enriched = [e for e in enriched if e.trade.status in ("OPEN", "PENDING_EXPIRED")]`.
  - **Closed trades** list: `closed_enriched = [e for e in enriched if e.trade.status == "CLOSED"]`.
  - Summary (PnL, R, win %, etc.) is computed only from **closed_enriched** (`compute_summary(closed)` in analytics_service_v2).

- **Expiry reconciliation** adds a **third** state and a path to CLOSED:
  - **PENDING_EXPIRED:** Set by `detect_expired_trade_candidates` when: trade.status == "OPEN", symbol not in broker positions, no exit_time (and total_exit_qty < total_entry_qty), and today > computed_expiry_date from symbol. Then the trade row is **updated** to status = 'PENDING_EXPIRED' and a row is inserted into **trade_expiry_candidates** (PENDING). This does **not** close the trade.
  - **CLOSED (EXPIRED):** When the user clicks “Yes, mark as closed” in the modal, `confirm_close_expired_trade` is called: the trade is **updated** to status = 'CLOSED', closed_reason = 'EXPIRED', closed_at = now, exit_time = now, avg_exit_price = 0, and total_exit_qty = total_entry_qty; the candidate row is updated to CONFIRMED.

**Truth table / rules (as implemented):**

| Condition | status in DB | Shown in UI as |
|-----------|--------------|----------------|
| Built from orders, net qty ≠ 0 | OPEN | Open trades |
| Built from orders, net qty = 0 | CLOSED | Closed trades |
| After expiry detection (no broker position, past expiry, no exit) | PENDING_EXPIRED | Open trades, with “✓ Close” |
| After user “Mark closed” for expired | CLOSED (closed_reason=EXPIRED) | Closed trades |
| Trade’s position key in deleted_position_keys | (excluded from query result) | Not shown |

**Edge cases (what is / isn’t implemented):**

- **Expiry (contract expired, no exit order):** Implemented via expiry reconciliation → PENDING_EXPIRED → user confirm → CLOSED. If user does **not** confirm and then clicks **Refresh**, `rebuild_trades_from_executions` runs and **replaces** all trades; the builder will put that trade back as **OPEN** (no exit execution), and PENDING_EXPIRED/EXPIRED state is **lost**. So “Mark closed” for expiry is **not** persisted across a full sync/rebuild.
- **Stop loss / target orders:** No special handling. If they are filled, they appear as executions and close or reduce the position via the same net-qty logic.
- **Cancelled / rejected orders:** Only COMPLETE/FILLED orders are synced; cancelled/rejected are not in executions, so they never create or close trades.
- **Intraday vs carry-forward:** Not distinguished in the schema or logic. Same net-qty logic for both.
- **Squares-off / auto square-off:** If the exchange/broker records them as orders, they would be synced as executions and close the trade when net goes to zero. No explicit “square-off” type.
- **Multi-day positions:** Supported: open trade stays OPEN until there are enough exit executions to bring net to zero. Date filter in the Journal only filters which trades are **shown** (entry or exit date in range); it does not change OPEN/CLOSED.
- **Partial exit:** Implemented: net qty decreases; when net reaches zero the trade is finalized as CLOSED; if net is still nonzero, the same trade stays OPEN with updated exit_value_sum/exit_qty_sum in the builder state.

### 8) Retrieval logic (how the Journal reads data)

- **Entry:** `get_enriched_trades_and_summary(date_from, date_to, status_filter, symbol_contains, strategy=None, invalidate_cache=True)` in `analytics_service_v2.py`. The Journal always passes `invalidate_cache=True` for the Trades tab, so the in-memory cache is not used for that call (cache is still cleared after expiry “Mark closed” and after dashboard sync).
- **Fetch:** `fetch_trades(...)` calls `repo.get_trades(from_date=date_from, to_date=date_to, status=status_filter, symbol_filter=symbol_contains, limit=2000)`.
- **Query** (`repository.get_trades`):
  - **Date range:** Applied in the **DB**: `(substr(entry_time,1,10) >= ? AND substr(entry_time,1,10) <= ?) OR (exit_time IS NOT NULL AND substr(exit_time,1,10) >= ? AND substr(exit_time,1,10) <= ?)` (for from_date and to_date). So a trade is included if **either** its entry date **or** its exit date falls in the range.
  - **Status:** In SQL: if status is "OPEN" then `status IN ('OPEN', 'PENDING_EXPIRED')`; else `status = ?` (CLOSED).
  - **Symbol:** `tradingsymbol LIKE ? OR exchange LIKE ?` with `%value%`.
  - **Order:** `ORDER BY entry_time DESC LIMIT 2000`.
  - **After query:** Trades whose position key (product-agnostic) is in **deleted_position_keys** are **filtered out** in Python. So date/status/symbol are in DB; deleted filter is in-memory.
- **Enrichment:** For each trade, `enrich_trade(trade, plan_lookup, config)` adds: holding_time_seconds (from entry/exit times), planned_risk_amount, r_basis (PLAN | INITIAL_SL | ESTIMATED), r_multiple (realized_pnl / planned_risk for CLOSED trades). plan_lookup comes from `repo.get_plans_by_trade_ids(trade_ids)`.
- **Summary:** `compute_summary(closed_enriched)` — only over the **closed** subset of the enriched list: total_pnl, total_R, win_rate, expectancy_R, max_drawdown_R (by exit_time order), avg_win_R, avg_loss_R. No mark-to-market or live PnL; all from stored realized_pnl and R.
- **Caching:** Key is a hash of (date_from, date_to, status, symbol_contains, strategy). Cache is in-memory (`_journal_cache`). It is cleared by `invalidate_journal_analytics_cache()` (after sync and after “Mark closed”). The Journal Trades tab passes `invalidate_cache=True`, so it always refetches.

### 9) UI rendering logic (Streamlit)

- **Summary:** Six cards in a row (Trades count, Total PnL (₹), Total R, Win %, Expectancy (R), Max Drawdown (R)). Implemented with `st.columns(6)` and HTML divs with dynamic font size by value length (ceiling 34px, floor 18px). No `st.dataframe` for summary.
- **Open trades:** Rendered by `_render_open_trades_with_delete_and_mark_closed`: a **header row** with `st.columns` and **one row per trade** with `st.columns`; each cell is `st.write(str(c))` or a button. Columns: Date, Symbol, Direction, Qty, Entry time, Exit time, Avg entry, Avg exit, PnL (₹), R, Holding, Status, then **✓ Close** (only if status PENDING_EXPIRED and there is a PENDING candidate for that trade_id), then **Delete** (trash). So the table is **custom** (columns + buttons), not `st.dataframe`. INR formatting uses `format_inr_indian` from `risk_dashboard/ui/widgets/margin_utilization`. No conditional coloring in the open table beyond the Close/Delete buttons.
- **Closed trades:** Rows are built with `_enriched_to_display_row`; then `st.dataframe(page_rows, use_container_width=True, hide_index=True, height=...)` for the current page. Pagination: Prev/Next buttons update `journal_v2_page` and rerun. Page size is 50 (`PAGE_SIZE`).
- **Modals:** “Mark as closed (expired)” and “Remove trade from system” are `@st.dialog`; they are shown when the corresponding session state key is set; buttons inside trigger DB/state updates and `st.rerun()`.
- **Refresh:** Any filter change or button click that updates session state calls `st.rerun()`, so the whole script runs again: expiry detection, fetch, summary, tables. No fragment or partial rerun.

**Performance:** On each run of the Trades tab, the code: (1) optionally fetches Kite positions (cached in session for the run), (2) loads OPEN trades from DB for expiry detection, (3) runs expiry detection (can write to DB), (4) invalidates cache, (5) calls `get_enriched_trades_and_summary(..., invalidate_cache=True)` which runs `get_trades` again and enriches all. So there are **two** full trade fetches per run (one for expiry, one for display). Plan lookup is one query per fetch. No N+1 in the table render; one loop over open_enriched and one dataframe for closed.

### 10) Logging and observability

- **Logging:** Standard `logging`; module loggers in `repository`, `sync_service`, `trade_service`, `order_trade_builder`, `dashboard_sync`, `analytics_service_v2`, `csv_import`, etc. Messages include counts (e.g. executions_inserted, trades_written, open_count) and validation errors from the builder. No dedicated “Journal” logger name; logs are per module.
- **Exceptions:** In Journal V2, `get_enriched_trades_and_summary` is wrapped in try/except; on exception it shows `st.error(f"Could not load trades: {e}")` and returns (no traceback in UI). `_get_positions_for_expiry` catches exception and sets session state to empty dict so expiry detection continues without broker positions. DB connections use get_journal_connection() which rolls back on exception and re-raises. If broker API fails (e.g. get_orders), the failure propagates to the Refresh button handler in app_v2 (which has a bare except and passes), so the user does not see an error message in the UI for refresh failure.
- **Broker/DB failure:** If the DB is unavailable, repository calls will raise; the Journal will show “Could not load trades” and stop rendering the rest of the Trades tab. If Kite is not authenticated, `ensure_kite()` raises; that is not called when only opening the Journal tab (positions are optional for expiry); it is called when Refresh is clicked.

---

## C. Open vs Closed logic (explicit rules)

- **OPEN (in DB):**
  - Set by **order_trade_builder** when, after processing all executions for that symbol, net quantity is **not zero** (remaining open position).
  - Set by **expiry reconciliation** to **PENDING_EXPIRED** when: status was OPEN, symbol not in broker positions, no exit_time, total_exit_qty < total_entry_qty, and today > parsed expiry date. (PENDING_EXPIRED is still “open” for display and for status filter "OPEN".)
- **CLOSED (in DB):**
  - Set by **order_trade_builder** when net quantity for that symbol becomes **zero** (close_time set, realized_pnl computed).
  - Set by **confirm_close_expired_trade** when user confirms “Mark closed” for a PENDING_EXPIRED trade: status → CLOSED, closed_reason → EXPIRED, closed_at and exit_time set, total_exit_qty set to total_entry_qty, avg_exit_price 0.
- **Display:**
  - **Open trades** table: all enriched trades with `trade.status in ("OPEN", "PENDING_EXPIRED")`.
  - **Closed trades** table: all enriched trades with `trade.status == "CLOSED"`.
  - **Summary** metrics: computed only from enriched trades with `trade.status == "CLOSED"`.
- **Filtering:** When user selects Status “Open”, the DB query uses `status IN ('OPEN', 'PENDING_EXPIRED')`. When “Closed”, `status = 'CLOSED'`. When “All”, no status filter.

---

## D. Data model (tables + columns)

- **executions:** id (PK), order_id, exchange_timestamp, tradingsymbol, exchange, instrument_type, transaction_type, quantity, price, product, segment, source, created_at. UNIQUE(order_id, exchange_timestamp, transaction_type, quantity, price).
- **trades:** id (PK), tradingsymbol, exchange, product, direction, entry_time, exit_time, status, net_quantity, total_entry_qty, total_exit_qty, avg_entry_price, avg_exit_price, realized_pnl, created_at, updated_at, entry_order_ids, exit_order_ids, computed_expiry_date, expiry_parse_type, closed_reason, closed_at. UNIQUE(exchange, tradingsymbol, product, entry_time). status ∈ {OPEN, PENDING_EXPIRED, CLOSED}.
- **trade_expiry_candidates:** id (PK), trade_id (FK trades.id), computed_expiry_date, detected_at, reason, candidate_status, notes, created_at, updated_at. candidate_status ∈ {PENDING, CONFIRMED, DISMISSED}.
- **trade_plans:** (id, trade_id, planned_date, tradingsymbol, direction, planned_entry, planned_sl, planned_target, planned_lots, qty_per_lot, strategy_label, notes, ...). Optional link to trades.
- **deleted_position_keys** (other DB): position_key (PK), deleted_at_utc.

---

## E. Known edge cases handled vs not handled

**Handled:**
- Dedupe of executions by (order_id, exchange_timestamp, transaction_type, quantity, price).
- Dedupe of built trades by (exchange, tradingsymbol, product, entry_time) before insert.
- Excluding deleted positions (product-agnostic key) from both rebuild and get_trades.
- Expiry: detect OPEN trades past expiry with no broker position and no exit → PENDING_EXPIRED; user can “Mark closed” → CLOSED (EXPIRED).
- Partial exits and scale-in/out via net-qty in the builder.
- Flip (long→short or short→long) in one symbol in the builder.

**Not implemented / caveats:**
- **Rebuild overwrites expiry state:** A full `rebuild_trades_from_executions` (e.g. on Refresh) **deletes all trades** and re-inserts only what the builder outputs. So any trade that was set to PENDING_EXPIRED or CLOSED with closed_reason=EXPIRED is **lost**; it becomes OPEN again if there is no exit execution. So “Mark closed” for expiry is **not** persistent across a full sync/rebuild.
- **No DB constraint** that status must be one of OPEN, PENDING_EXPIRED, CLOSED.
- **No strategy/tag filter** in the repository (strategy is ignored).
- **Order_trade_builder** groups by **tradingsymbol only**; same symbol on two exchanges could in theory be merged (depends on data). Exchange and product are stored per trade from the first order of that symbol.
- **Potential bug:** In `order_trade_builder.py` line 317, `exit_order_ids=list(open_trade["entry_order_ids"])` is used instead of `open_trade["exit_order_ids"]` when building the BuiltTrade; exit_order_ids would be wrong for that trade.
- **Cancelled/rejected orders:** Not in executions; no explicit handling.
- **Intraday vs carry-forward:** Not distinguished.
- **Mark-to-market / live PnL** for open trades: Not implemented; open trade PnL is not shown (PnL column shows “—” for OPEN in the row).

---

## F. File map (paths and responsibility)

**UI**
- `risk_dashboard/ui/app_v2.py` — V2 app entry; creates Journal tab and calls `render_journal_v2()`.
- `risk_dashboard/ui/v2/journal_v2.py` — Renders Journal V2: filters, Trades tab (summary, open table, closed table, modals, expiry detection), Plans tab (delegates to v1).
- `risk_dashboard/ui/pages/journal.py` — V1 Journal page and `_render_plans_tab` (used by Journal V2 for the Plans tab).
- `risk_dashboard/ui/widgets/date_range_filter.py` — Date range popover for Journal (and others).
- `risk_dashboard/ui/widgets/margin_utilization.py` — `format_inr_indian` for INR formatting.

**DB and models**
- `risk_dashboard/journal/settings.py` — `JOURNAL_DB_PATH`, `SYNC_DAYS_BACK`, etc.
- `risk_dashboard/journal/db.py` — `init_journal_db`, `get_journal_connection`, schema and migrations.
- `risk_dashboard/journal/schema.sql` — Base schema for executions, trades, strategy_labels, trade_plans, plan_to_trade_links.
- `risk_dashboard/journal/models.py` — ExecutionRow, TradeRow, TradePlanRow dataclasses.

**Repository and retrieval**
- `risk_dashboard/journal/repository.py` — JournalRepository: upsert_execution, get_executions, get_executions_as_order_like_list, upsert_trade, replace_trades_from_built, get_trades, get_trades_for_display, update_trade_expiry_fields, get_expiry_candidates, insert_expiry_candidate, update_expiry_candidate_status, get_plans_by_trade_ids, _row_to_trade, etc.
- `risk_dashboard/journal/analytics_service_v2.py` — fetch_trades, enrich_trade, compute_summary, get_enriched_trades_and_summary, cache key/hash, invalidate_journal_analytics_cache, get_journal_config.

**Broker and sync**
- `risk_dashboard/broker/kite_client.py` — get_orders, get_positions (Kite Connect API wrappers).
- `risk_dashboard/journal/sync_service.py` — sync_executions_from_kite_orders (filter COMPLETE/FILLED, time window, upsert executions).
- `risk_dashboard/journal/dashboard_sync.py` — run_dashboard_trade_sync (init DB, get_orders, sync executions, rebuild trades, invalidate cache).
- `risk_dashboard/kite_auth.py` — ensure_kite (used by Refresh and by Journal for positions when needed).

**Trade-building and grouping**
- `risk_dashboard/journal/order_trade_builder.py` — build_trades_from_orders, preprocess_orders, _build_trades_for_symbol, _finalize_trade (OPEN/CLOSED by net qty), _validate_trades.
- `risk_dashboard/journal/trade_service.py` — group_executions_into_trades (alternate grouping from ExecutionRow), run_grouping_for_recent_executions, rebuild_trades_from_executions (calls order_trade_builder and replace_trades_from_built).

**Expiry reconciliation**
- `risk_dashboard/journal/expiry_reconciliation.py` — parse_expiry_date, get_expiry_settings, get_current_broker_open_symbols, detect_expired_trade_candidates, confirm_close_expired_trade.

**Deleted positions**
- `risk_dashboard/storage/deleted_positions.py` — build_position_key, build_position_key_from_trade_row, build_position_key_from_built_trade, get_deleted_position_keys, is_position_key_deleted, add_deleted_position (separate SQLite DB under ~/.kite/risk_dashboard.db).

**Config and utilities**
- `risk_dashboard/storage/store.py` — get_config, set_config (used for journal config, expiry_reconciliation settings).
- `risk_dashboard/ui/v2/theme.py` — Font and layout constants used in Journal cards/tables.

**Import (v1 / backfill)**
- `risk_dashboard/journal/csv_import.py` — CSV/XLSX import to executions (column mapping, date parsing); not called from Journal V2 UI directly.

**Plans (v1 reused in V2)**
- `risk_dashboard/journal/plan_service.py` — create_plan, get_plans_for_month, get_plan_by_id, update_plan, delete_plan, compute_planned_metrics, etc.; used by _render_plans_tab.

This audit describes the implementation as of the current codebase; no code was modified.
