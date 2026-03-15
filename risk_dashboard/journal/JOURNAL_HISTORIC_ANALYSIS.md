# Journal – Historic Trade Retrieval: Full Analysis

## 1. What we use today

### API used: `kite.orders()`

- **Where:** `risk_dashboard/broker/kite_client.py` → `get_orders(kite)` → `kite.orders()`
- **Kite endpoint:** `GET /orders` (no parameters)
- **Official docs:** “The order history or the order book is **transient as it only lives for a day** in the system. When you retrieve orders, you get **all the orders for the day** including open, pending, and executed ones.”
- **So:** The API returns **only the current trading day’s orders**. There is **no** `from_date` / `to_date` (or any) parameter. Past days are **not** available via this API.

### What the API returns (order object)

Typical fields we care about (from Kite docs and examples):

| Field                  | Type   | Our use                          |
|------------------------|--------|----------------------------------|
| `order_id`             | string | Unique key, idempotency          |
| `status`               | string | We keep only COMPLETE / FILLED   |
| `exchange`             | string | NSE, NFO, BSE, etc.              |
| `tradingsymbol`        | string | Instrument                       |
| `transaction_type`     | string | BUY / SELL                       |
| `quantity`             | int    | Order qty                        |
| `filled_quantity`      | int    | We use this as execution qty     |
| `average_price`        | float  | We use this as execution price   |
| `price`                | float  | Fallback if no average_price     |
| `product`              | string | NRML, MIS, CNC, etc.             |
| `exchange_timestamp`   | string | Execution time (we store this)   |
| `order_timestamp`      | string | Fallback if no exchange_timestamp|
| `instrument_type`     | string | Optional                         |

We do **not** use: `exchange_order_id`, `parent_order_id`, `variety`, `order_type`, `validity`, etc.

### How we map to our DB (sync_service)

1. **Input:** List of order dicts from `kite.orders()`.
2. **Filters (all must pass):**
   - `status` in `{"COMPLETE", "FILLED"}`
   - `exchange == "NFO"` (if `nfo_only=True`)
   - Order’s timestamp in “sync window”: `from_dt <= exchange_timestamp (or order_timestamp) <= to_dt`
   - `days_back` default = 2, so window is “today” and “yesterday” in UTC
3. **One execution per order:** We do **not** call `order_trades(order_id)` for multiple fills. One COMPLETE order → one row in `executions` with:
   - `quantity` = `filled_quantity` (else `quantity`)
   - `price` = `average_price` (else `price`)
4. **Idempotency:** Unique on `(order_id, exchange_timestamp, transaction_type, quantity, price)`. Same order synced again → no duplicate.

So mapping is correct for **whatever orders the API gives us**. The only problem is **the API gives us only today**.

---

## 2. Why historic trades don’t show up

- **Kite Connect does not expose historic orders or trades by date.**
  - `GET /orders` → **current day only**
  - `GET /trades` → **current day only** (all executed trades for the day)
  - `GET /orders/:order_id` → history of **one** order by ID (status changes, etc.), not “all orders for a date”
  - There is **no** endpoint like “orders from date X to Y”.

So:

- **Dashboard “Sync now” / autosync:** Calls `kite.orders()` → only today’s orders → only today’s NFO COMPLETE orders get written to `executions` and then grouped into `trades`. Any trade from a **past** day was never in the API response, so it can never appear.
- **Script `import_historic_trades.py`:** Same. It also uses `kite.orders()`. So it also gets **only current day**. The comment “Sync with a larger window for historic (e.g. last 7 days if API ever returns more)” is hopeful: the API does **not** return more, so `days_back=7` only filters the **same** (today-only) list by our date window. It does **not** magically create past days’ data.

So historic retrieval “not working” is expected: **we never receive past days’ orders from the API.**

---

## 3. What *would* be needed for true historic (via API)

- An API that accepts a date range and returns orders/trades for those dates. **Kite Connect does not provide this.** So we cannot fix “historic” by changing our code or “using the right API” — the capability isn’t there.

---

## 4. Options for historic data

1. **Use today only (current design)**  
   - Sync runs every day; we accumulate one day at a time. We **cannot** backfill older days via API.

2. **Manual CSV import (recommended for backfill)**  
   - Zerodha Console / Reports: you can download order/trade reports (e.g. contract notes or trade book) for past dates (e.g. up to 365 days, depending on report).  
   - If the report is CSV (or can be exported to CSV), we can add an **“Import from CSV”** in the Journal: you upload the file, we parse rows and insert into `executions` (same schema), then run the existing grouping. That gives you historic trades in the journal without needing a historic orders API.

3. **Use `kite.trades()` for today**  
   - `GET /trades` returns **today’s** executed trades at **fill** level (multiple rows per order if partially filled). We could optionally sync from `kite.trades()` instead of (or in addition to) `kite.orders()` for **today only**, to get finer execution detail. It does **not** help for past days.

---

## 5. Summary table

| Source              | API / method      | Date scope     | What we do with it                          |
|---------------------|-------------------|----------------|---------------------------------------------|
| Live sync / import  | `kite.orders()`   | Current day only | Filter NFO + COMPLETE, map to `executions` |
| Historic (past days)| —                 | **Not available** | Need CSV import from Zerodha reports      |

So: **historic trade retrieval is not working because the Kite APIs we use only return the current day.** The code and mapping are correct for that; the limitation is the API.

---

## 6. Historic via CSV import (added)

- **Journal → "Import historic CSV" tab:** Upload a CSV (e.g. Zerodha Trade book: Console → Reports → Tradebook → Download CSV).
- **Columns we accept (flexible names):**
  - **Date/time:** `exchange_timestamp`, `order_timestamp`, `order time`, `trade date`, `date`, `time`, `fill_timestamp`, etc.
  - **Symbol:** `tradingsymbol`, `trading symbol`, `symbol`, `instrument`
  - **Exchange:** `exchange`, `segment` (we only import NFO if "Import only NFO" is checked)
  - **Side:** `transaction_type`, `transaction type`, `type`, `side`, `buy/sell` (values BUY/SELL or buy/sell)
  - **Quantity:** `quantity`, `filled_quantity`, `filled quantity`, `qty`
  - **Price:** `price`, `average_price`, `average price`, `fill price`
  - **Product:** `product`, `Product` (default NRML)
  - **Order ID (optional):** `order_id`, `order id` — if missing we use a row-based id for idempotency.
- After import we run the same grouping logic, so **trades** and **Trades** tab will show historic data.
