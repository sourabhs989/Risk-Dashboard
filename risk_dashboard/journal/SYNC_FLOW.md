# Journal Sync Flow: Orders → Executions → Trades → Dashboard

This document explains how Kite orders become executions, how executions are matched and grouped into trades, and how the dashboard displays them. Use it to debug “trades don’t reflect today’s activity”.

---

## 1. Kite orders – what the Sync button fetches

- **Source:** `kite.orders()` (via `get_orders(kite)` in `broker/kite_client.py`).
- **What Kite returns:** The API typically returns a list of orders; the exact window (e.g. “today only” or “last N days”) is defined by Kite. We do not pass a date filter; we get whatever list Kite gives.
- **Debug:** Run `python scripts/debug_journal_sync.py` to print:
  - Total number of orders returned.
  - A sample order (keys and first row).
  - How many of those pass the sync filters (see below).

If the count is 0, the dashboard cannot show new activity because no orders are being considered.

---

## 2. Matching orders to the journal: orders → executions

Sync does **not** match “orders to current trades” directly. It turns **orders into rows in the `executions` table**. Trades are derived later from executions.

### 2.1 Filters applied to each order

An order is **considered** only if all of the following hold:

| Filter | Meaning |
|--------|--------|
| **Status** | `status` is `COMPLETE` or `FILLED` (executed). |
| **Exchange** | `exchange` is `NFO` (F&O only when `nfo_only=True`). |
| **Sync window** | `exchange_timestamp` (or `order_timestamp`) is between `now - SYNC_DAYS_BACK` and `now` (default **2 days**). |

If any of these fail, the order is skipped (not written to the DB).

### 2.2 How an order becomes an execution

- **One Kite order** (one fill at `average_price`) → **one row** in `executions`.
- Fields taken from the order: `order_id`, `exchange_timestamp`, `tradingsymbol`, `exchange`, `transaction_type`, `quantity` / `filled_quantity`, `average_price` / `price`, `product`, etc.
- **Idempotence:** The table has a **UNIQUE** constraint on  
  `(order_id, exchange_timestamp, transaction_type, quantity, price)`.  
  Insert is “insert or ignore”: if that row already exists (e.g. from a previous Sync or CSV import), the insert is skipped. So we **do not** match “this order to an existing trade”; we only ensure **this fill exists once** in `executions`.

### 2.3 Outcome

- **Executions** = ground truth list of fills (from Kite sync and/or CSV import).
- There is no separate “match orders to current trades” step; **trades are recomputed from all executions** in the next step.

---

## 3. How executions are turned into trades (grouping)

Trades are **not** stored in Kite; they are **computed** from the local `executions` table.

### 3.1 Grouping logic

1. **Group by instrument**  
   All executions with the same `(exchange, tradingsymbol, product)` are handled together.

2. **Sort by time**  
   Within each instrument, executions are processed in order of `exchange_timestamp` (ascending).

3. **Net quantity (position)**
   - Each execution has a **side**: BUY (+qty) or SELL (-qty).
   - We keep a running **net position** for that instrument.
   - **Open a trade:** When net goes from **0 to non-zero** (first BUY or first SELL that starts a position).  
     We record `entry_time`, direction (LONG/SHORT), and start accumulating entry/exit value.
   - **Close a trade:** When net goes from **non-zero to 0** (position fully closed).  
     We compute avg entry, avg exit, realized PnL and write one **CLOSED** trade row.
   - **Partial add/exit:** If net stays non-zero, we keep adding to the same open position (entry/exit value and qty updated); when net later hits 0, we close one trade.

4. **One row per logical trade**  
   Each “open” event creates one trade; when that position is fully closed, that trade gets `status=CLOSED` and `realized_pnl`. If there is still open qty at the end, one **OPEN** trade row remains for it.

### 3.2 Where this is stored

- **Table:** `trades`  
- **Unique key:** `(exchange, tradingsymbol, product, entry_time)`.  
  So we **upsert** by that key: same instrument + same `entry_time` → update that row (exit_time, status, qty, avg exit, PnL, etc.).

### 3.3 When grouping runs

- After **Sync:** we call `run_grouping_for_recent_executions(nfo_only=True)` **without** date filters, so it loads **all** NFO executions from the DB and re-runs the grouping for every instrument. That way, any new execution inserted by Sync is included, and open/closed trades are consistent with the full execution history.

### 3.4 Outcome

- **Trades** = list of logical open/closed positions derived from executions.  
- “Matching” here means: **which executions belong to which trade** is determined only by (instrument + time order + net qty). There is no separate “match to current trades” step; we rebuild trades from executions every time we run grouping.

---

## 4. How the dashboard shows trades

- **UI:** Journal page → **Trades** tab.
- **Data:** `repo.get_trades_for_display(from_date, to_date, status=OPEN or CLOSED, symbol_filter=...)`.
- **Source:** Reads from the **`trades`** table (after Sync has updated `executions` and grouping has updated `trades`).
- **Filter:** Only trades whose **entry_time** falls in the selected date range (and optional symbol) are shown.  
  So “today” means: **entry_time date = today**. If you expect to see activity from “today”, either:
  - New executions from today were synced and grouped into trades with **entry_time** today (new positions opened today), or  
  - An existing open trade was **closed** today; that trade’s row is updated (exit_time, PnL) but its **entry_time** stays the day it was opened, so it appears in the dashboard when the selected date range **includes that entry date**, not only “today”.

So:

- **New trade opened and closed today** → entry_time = today → appears in “today” range.
- **Trade opened yesterday, closed today** → entry_time = yesterday → appears when range includes yesterday; closed today is reflected in exit_time and PnL.
- **Trade opened today, still open** → entry_time = today → appears in “today” range as OPEN.

---

## 5. Quick checklist if “trades don’t reflect today”

1. **Does Kite return any orders?**  
   Run `python scripts/debug_journal_sync.py`. If “kite.orders() returned: 0”, the problem is upstream (Kite API / token / day).

2. **Do any orders pass the sync filters?**  
   Same script prints “Orders that pass all filters: N”. If N is 0, check:
   - `exchange_timestamp` (or `order_timestamp`) is within the last 2 days (and timezone).
   - `status` is COMPLETE/FILLED.
   - `exchange` is NFO.

3. **After Sync, does the DB have today’s data?**  
   Run `python scripts/debug_journal_sync.py --sync`. Check:
   - “Executions with exchange_timestamp date = today”.
   - “Trades with entry_time date = today”.
   - “get_trades_for_display(today, today): OPEN=…, CLOSED=…”.

4. **Date range on the dashboard**  
   In the Trades tab, “From” and “To” must include the **entry** date of the trades you expect. Default is “first day of current month” to “today”, so today’s entries are included if they exist in `trades`.

5. **Grouping ran after Sync**  
   Sync inserts into `executions`; the dashboard reads `trades`. So `run_grouping_for_recent_executions()` must run after Sync (it does when you press Sync). If you only insert executions by another path (e.g. script), run grouping so that `trades` is updated.

---

## 6. Summary

| Step | What happens | Outcome |
|------|----------------|--------|
| 1. Kite orders | `kite.orders()` returns a list | Raw orders (may be today/recent only by Kite’s behaviour) |
| 2. Sync filters | NFO, COMPLETE, 2-day window | Subset of orders “eligible” for journal |
| 3. Orders → executions | One row per order (fill), UNIQUE on (order_id, …) | `executions` table updated (idempotent) |
| 4. Grouping | All NFO executions → net qty per instrument → open/close | `trades` table upserted by (exchange, tradingsymbol, product, entry_time) |
| 5. Dashboard | get_trades_for_display(from_date, to_date, status) | Trades tab shows rows from `trades` in the selected date range |

There is no step that “matches orders to current trades”; we **sync orders into executions**, then **recompute trades from all executions**, then **display trades** by date range.
