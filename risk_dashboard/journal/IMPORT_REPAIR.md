# Historic Trade Import: Repair and Re-import

## Problem

The previous dedup logic used `(order_id, exchange_timestamp, transaction_type, quantity, price)` and incorrectly collapsed multiple valid fills into one. Kite tradebook files include `trade_id`, which is the true fill-level identity. Rows with the same composite but different `trade_id` are distinct fills and must not be merged.

## Fix (Implemented)

- **Schema**: Added `trade_id` column; dedup is now trade_id-first when present.
- **Import**: Reads `trade_id` from CSV/XLSX (columns: trade_id, trade id, Trade ID, etc.).
- **Fallback**: Files without `trade_id` still use the legacy composite key (backward compatible).

## Data Cleanup Before Re-import

**Recommended: Clear csv_import executions, then re-import**

1. Run the repair script (removes only rows with `source='csv_import'`; keeps Kite-synced executions):

```bash
python -m risk_dashboard.journal.repair_csv_import
```

Or run manually:

```python
from risk_dashboard.journal.db import init_journal_db
from risk_dashboard.journal.repository import JournalRepository
from risk_dashboard.journal.trade_service import rebuild_trades_from_executions

init_journal_db()
repo = JournalRepository()
deleted = repo.clear_csv_import_executions()
print(f"Deleted {deleted} csv_import executions")
_, trades_count, _ = rebuild_trades_from_executions(repo=repo)
print(f"Rebuilt {trades_count} trades")
```

2. Re-upload your historic tradebook files (CSV/XLSX) via Journal V2 → Upload history.

**Alternative: Full reset**

If you prefer a clean slate (removes all executions and trades):

```python
from risk_dashboard.journal.db import init_journal_db
from risk_dashboard.journal.repository import JournalRepository

init_journal_db()
repo = JournalRepository()
exec_deleted, trade_deleted = repo.clear_executions_and_trades()
print(f"Deleted {exec_deleted} executions, {trade_deleted} trades")
```

Then re-import all historic files and run a Kite sync (Refresh) for current-day data.

## Delete paths (executions table)

Only these code paths remove rows from `executions`:

| Location | Condition | When it runs |
|----------|-----------|--------------|
| `repository.clear_csv_import_executions()` | `DELETE FROM executions WHERE source = 'csv_import'` | Only when you run `python -m risk_dashboard.journal.repair_csv_import` (or call it explicitly). **Not** called during app page render, sync, or upload. |
| `repository.clear_executions_and_trades()` | `DELETE FROM executions` (all rows) | Only when called explicitly (e.g. manual full reset). **Not** called during app, sync, or upload. |

The V2 upload flow and `run_dashboard_trade_sync` (Refresh) do **not** call either. So csv_import rows are never removed during or immediately after upload.

## Expected Outcomes After Clean Re-import

For Kite tradebook files that include `trade_id`:

| Symbol | Expected |
|--------|----------|
| CRUDEOILM26MARFUT | Net to zero (correct buy/sell pairs preserved) |
| NIFTY2631024000CE | Net to zero (all valid fills included) |
| BANKNIFTY26MAR60000CE | Correct position; no false open short |
| NIFTY2630224200PE | Separate expiry/lifecycle (no change to dedup) |
