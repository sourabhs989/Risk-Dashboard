# P0 data architecture — implementation summary

## 1. What changed

### Schema (additive migrations in `db.py` → runs on `init_journal_db()`)

| Addition | Purpose |
|----------|---------|
| **`ingestion_batches`** | `id`, `source`, `started_at`, `completed_at`, `status`, `file_name`, `notes`, `created_at` |
| **`trades.stable_trade_id`** | TEXT; deterministic id from `BuiltTrade.trade_id` |
| **UNIQUE index** | `idx_trades_stable_trade_id` on `stable_trade_id` WHERE NOT NULL |
| **`executions.ingestion_batch_id`** | INTEGER NULL → which batch inserted the row |
| **`trade_plans.stable_trade_id`** | TEXT NULL → durable link to logical trade |
| **`plan_to_trade_links.stable_trade_id`** | TEXT NULL |

### Code / files

| File | Change |
|------|--------|
| `db.py` | P0 migrations block (table + ALTERs + index) |
| `repository.py` | `create_ingestion_batch`, `complete_ingestion_batch`; `upsert_execution(..., ingestion_batch_id)`; **`replace_trades_from_built`** upsert-by-`stable_trade_id` + DELETE orphans + **`_relink_plans_to_trades_conn`**; `create_plan` + `stable_trade_id`; `update_plan_trade_link`; `get_plans_by_stable_trade_ids` |
| `sync_service.py` | Per sync: batch `kite_sync` → STARTED → inserts with `ingestion_batch_id` → COMPLETED/FAILED |
| `csv_import.py` | Batch `csv_import` + optional `file_name`; `ingestion_batch_id` on inserts; complete batch |
| `models.py` | `ExecutionRow.ingestion_batch_id`, `TradeRow.stable_trade_id`, `TradePlanRow.stable_trade_id` |
| `plan_service.py` | `create_plan(..., stable_trade_id=...)` |
| `analytics_service_v2.py` | After `get_plans_by_trade_ids`, fill gaps via `get_plans_by_stable_trade_ids` |
| `ui/v2/journal_v2.py` | `import_executions_from_csv(..., file_name=filename)` |
| `ui/pages/journal.py` | `import_executions_from_csv(..., file_name=file.name)` |

---

## 2. Migration behavior (existing DBs)

1. On next app start / `init_journal_db()`, migrations run **additively** (no data dropped by migration SQL itself).
2. **Existing `executions` rows**: `ingestion_batch_id` stays **NULL** (legacy).
3. **Existing `trades` rows**: `stable_trade_id` **NULL** until first **rebuild**.
4. **First rebuild after deploy**:  
   - `replace_trades_from_built` **DELETE**s trades where `stable_trade_id IS NULL` or not in the new build set → **old trade rows without stable id are removed** (same net effect as previous DELETE-all, but then only built trades remain with stable ids).  
   - **New** inserts get `stable_trade_id` set; **matching** stable ids **UPDATE** in place → **`trades.id` preserved** for that logical trade across rebuilds.
5. **`trade_plans`**: rows with **`stable_trade_id` set** get **`trade_id` rehydrated** after each rebuild via `_relink_plans_to_trades_conn`. Rows with **only** old integer `trade_id` and **no** `stable_trade_id` are **not** auto-fixed (see limitations).

---

## 3. Linkage behavior after rebuild

- **Stable key**: `BuiltTrade.trade_id` (hash of `tradingsymbol|open_time|direction`) is stored as **`trades.stable_trade_id`**.
- **Rebuild**: For each built trade, either **UPDATE** the row with that `stable_trade_id` (keeps **`trades.id`**) or **INSERT** if new.
- **Plans**: When a plan is created with `trade_id`, **`stable_trade_id` is copied** from `trades.stable_trade_id` if present. After rebuild, **`UPDATE trade_plans SET trade_id = (SELECT id FROM trades WHERE stable_trade_id = trade_plans.stable_trade_id)`** runs so integer FK matches the current row again.
- **Analytics**: Resolves plan by `trade_id` first; if missing, by **`stable_trade_id`** via `get_plans_by_stable_trade_ids`.

So: **once a plan has `stable_trade_id` populated**, rebuilds no longer break R-enrichment or FK consistency for that plan.

---

## 4. Remaining limitations

| Limitation | Note |
|------------|------|
| **Plans without `stable_trade_id`** | Created before P0 or never linked with a trade that had `stable_trade_id` → first rebuild after upgrade may orphan `trade_id`. User should re-attach or run one sync+rebuild after linking. |
| **`trade_expiry_candidates`** | Still keyed by integer `trade_id`; preserved if trade row **id** unchanged (true when same `stable_trade_id` updates in place). New trades get new ids. |
| **Duplicate Kite inserts** | Still no `ingestion_batch_id` on duplicate-skip path (row not inserted). |
| **Raw API payloads** | Not stored (out of scope). |
| **`upsert_trade` (legacy path)** | Does not set `stable_trade_id` (grouping path rarely used vs builder). |

---

## 5. Manual test checklist

- [ ] **Stable ids**: Refresh dashboard (sync + rebuild). `SELECT stable_trade_id FROM trades` — every row non-null; same symbol+entry+direction → same stable id across two rebuilds.
- [ ] **Id stability**: Note `trades.id` for one open trade; rebuild twice; `id` unchanged for that stable trade.
- [ ] **Kite batch**: After sync, `SELECT * FROM ingestion_batches ORDER BY id DESC LIMIT 5` — `source=kite_sync`, `status=COMPLETED`; new executions have `ingestion_batch_id` set (only on rows actually inserted this run).
- [ ] **CSV batch**: Import CSV with `file_name`; new batch row `source=csv_import`, `file_name` set; inserted rows have `ingestion_batch_id`.
- [ ] **Plan link**: Create/link plan to a trade (with stable id). Rebuild. `trade_plans.trade_id` still points to valid `trades.id`; Journal R enrichment still shows plan risk for that trade.
- [ ] **Re-import same CSV**: Duplicates skipped; batch still completes; no duplicate executions.

---

*End of P0 implementation doc.*
