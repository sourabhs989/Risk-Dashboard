# Journal: Data lifecycle

To verify the pipeline without the UI, run: **`python scripts/journal_pipeline_debug.py`** (or pass a file path to test with your XLSX/CSV).

---

## 1. How data is gathered

**From reports (historic):**
- You download a **Trade book** (or PnL report) from Zerodha Console → Reports → Tradebook → Download (XLSX or CSV).
- In the app: **Journal** page → **Import historic CSV** tab → upload the file → click **Import and build trades**.

**From Kite (current day only):**
- **Sync now** on the Journal page (or the 5‑minute auto-refresh) calls Kite’s `orders()` API and syncs **today’s** NFO orders into the journal.

So: **historic** = from your uploaded file; **today** = from Kite.

---

## 2. Where it is stored

**Database:** SQLite file at **`data/journal.db`** (under the project root).  
**Single source of path:** `risk_dashboard/journal/settings.py` → `JOURNAL_DB_PATH`. The same path is used by `db.py`, `JournalRepository`, the UI (via the repo), and the debug script. There is no other DB path in the journal flow.

**Tables:**
- **`executions`** – One row per fill: order_id, exchange_timestamp, tradingsymbol, exchange, transaction_type (BUY/SELL), quantity, price, product, segment, source (e.g. `kite` or `csv_import`). This is the raw “ground truth.”
- **`trades`** – Grouped logical trades: same instrument, ordered by time; net quantity opens/closes trades. Columns include tradingsymbol, exchange, product, direction (LONG/SHORT), entry_time, exit_time, status (OPEN/CLOSED), total_entry_qty, total_exit_qty, avg_entry_price, avg_exit_price, realized_pnl.

**Flow:**  
Uploaded file (or Kite orders) → parsed and written into **`executions`** → **grouping** runs and writes/updates **`trades`**.

---

## 3. How it is shown on the UI

- **Journal** page → **Trades** tab.
- The tab calls **`repo.get_trades_by_date_for_display(from_date, to_date, ...)`** with the **month** you pick. The repository reads from the same `data/journal.db`, filters by date (and status/symbol), and returns **display-ready rows** (rounded numbers, time-only strings) already grouped by entry date.
- The UI **only renders**: it does not compute PnL, averages, or formatting. All of that is done when writing (grouping → trades table) or in the repository when reading for display.

So: **DB** = `data/journal.db`. **UI** = one repo call → list of (date, rows) → `st.dataframe(rows)` per date. No extra logic between DB and display.

---

## 4. One-line summary

**Gathered:** Report file (Import tab) or Kite (Sync now) → **Stored:** `data/journal.db` (executions then trades) → **Shown:** Journal → Trades tab (by selected month).
