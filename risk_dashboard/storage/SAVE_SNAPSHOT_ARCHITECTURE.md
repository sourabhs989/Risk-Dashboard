# Save / daily snapshot feature — architecture assessment

**Task:** Understand the primitive Save/snapshot feature before P1 analytics.  
**Scope:** No code changes; analysis only.

---

# 1. Executive Summary

The **“Save”** feature is **not** journal-backed analytics. It is a **Control Center–centric, point-in-time capture** of **margin utilization, open-risk exposure, today’s closed-trade stats, and guardrail labels**, stored as **one JSON blob per calendar day (IST)** in **`~/.kite/risk_dashboard.db`**. Saves are **idempotent per day** (upsert by date): the **latest** manual or auto run **overwrites** that day’s row. Values are computed **on the Streamlit server** from **live Kite margins**, **session exposure** (`get_exposure_result`), and **`journal.db` closed trades**—frozen at save time with **no lineage** to ingestion batches or trade rebuilds. It is best described as **lightweight dashboard history + UI convenience**, **not** an analytics mart. A **separate** table **`daily_summary`** in the same DB holds **journal-derived EOD metrics** per day (more reproducible for PnL); the Save payload is **richer intraday state** but **less trustworthy** for long-horizon equity curves unless tightened.

---

# 2. Discovery Map

| Artifact | Role |
|----------|------|
| **`risk_dashboard/ui/app_v2.py`** | Global **💾** button; sets `st.session_state["v2_do_save"] = True` → rerun |
| **`risk_dashboard/ui/v2/control_center.py`** | **`render_control_center()`**: builds payload via **`_build_snapshot_payload()`**; **autosave** every **3h** or if no row today; **manual** save when `v2_do_save`; calls **`upsert_snapshot`**, **`get_snapshot`** |
| **`risk_dashboard/storage/daily_snapshots.py`** | Table **`daily_snapshots_v2`**, **`upsert_snapshot`**, **`get_snapshot`** |
| **`risk_dashboard/storage/store.py`** | **`DB_PATH`** = `~/.kite/risk_dashboard.db` (same file as snapshots) |
| **`risk_dashboard/ui/v2/data_helpers.py`** | **`compute_today_summary()`**, **`get_trades_closed_today()`** → journal closed trades, **local `date.today()`** |
| **`risk_dashboard/storage/daily_summary.py`** | **Related but distinct**: table **`daily_summary`**, **`ensure_previous_day_snapshot()`** (yesterday’s journal PnL), invoked from Control Center **before** snapshot payload build |
| **`risk_dashboard/ui/widgets/open_exposure.py`** | **`get_exposure_result()`** → positions, risk rupees, SL counts (session/Kite) |
| **`risk_dashboard/broker/kite_client.py`** | **`fetch_margins`** for margin KPIs |

**Not in scope of Save button:** Journal “Save as plan”, Settings “Save”, hedge JSON saves.

---

# 3. End-to-End Flow

1. User opens **Control Center** (or any V2 tab then switches—Save only acts when Control Center runs).
2. **`render_control_center()`** runs: optional **`run_dashboard_trade_sync(kite)`** (cooldown 60s), **`fetch_margins`**, **`get_exposure_result()`**, **`compute_today_summary()`**, **`ensure_previous_day_snapshot(risk_per_trade)`** (writes **`daily_summary`** for yesterday if missing).
3. **`_build_snapshot_payload(...)`** assembles a **dict** (margin %, open risk, counts, today’s realized PnL/R from journal, guardrail strings).
4. **Autosave:** `today_str = snapshot_today_ist()` (IST date). If no snapshot for today **or** last `snapshot_ts` ≥ **3 hours** ago → **`upsert_snapshot(today_str, payload, "auto")`**.
5. **Manual Save:** User clicks **💾** in app bar → next rerun Control Center sees **`v2_do_save`** → **`upsert_snapshot(..., "manual")`** → toast + rerun.
6. **Read path:** **`get_snapshot(date)`** returns row + parsed JSON payload. UI shows **“Last snapshot: HH:MM:SS (manual|auto)”**—no other feature reads this table in-repo (grep shows only Control Center + daily_snapshots module).

---

# 4. Storage Schema

**Database file:** **`Path.home() / ".kite" / "risk_dashboard.db"`** — **not** `journal.db`.

**Table:** `daily_snapshots_v2` (created in **`daily_snapshots._ensure_table`**)

| Column | Type (SQLite) | PK | Unique | Nullable | Notes |
|--------|---------------|----|--------|----------|-------|
| `snapshot_date` | TEXT | **YES** | PK | NO | `YYYY-MM-DD`, **IST calendar day** |
| `snapshot_ts` | TEXT | — | — | NO | ISO UTC when row written/updated |
| `source` | TEXT | — | — | NO | `"manual"` \| `"auto"` |
| `version` | TEXT | — | — | YES | fixed `"v2"` on write |
| `payload` | TEXT | — | — | NO | **JSON** object |

**Indexes:** none beyond PK.  
**Uniqueness:** **one row per `snapshot_date`** (replace on conflict).

**Related table (same DB):** `daily_summary` — normalized columns for **date**, realized PnL/R, trade counts, optional EOD risk/margin columns; **journal-driven** for PnL; **not** the Save payload.

---

# 5. Snapshot Grain

**One row = one calendar day (IST) + the last write that day.**

- Not append-only: **multiple saves same day → single row overwritten**.
- Not “one click = one immutable event”: **no history of intraday saves**.
- Semantically: **“End of last Control Center render that day”** (or last autosave interval), i.e. **dashboard state at a point in time**, keyed by **IST date** only (no account id—single user implied).

---

# 6. Stored Fields Inventory

Payload keys from **`_build_snapshot_payload`** (`control_center.py`):

| Field | Classification | Notes |
|-------|----------------|--------|
| `margin_utilized_pct` | **Derived** | From Kite margins + `margin_dashboard_view` (used %) |
| `margin_available` | **Raw/operational** | Broker field |
| `margin_used` | **Raw/operational** | Broker utilised debits |
| `open_risk_value` | **Derived** | Exposure engine total ₹ at risk |
| `open_risk_pct` | **Derived** | vs `risk_capital` config |
| `positions_without_sl` | **Derived** | Count from exposure |
| `positions_partial_sl` | **Derived** | Partial SL count |
| `open_positions_count` | **Derived** | All positions rows |
| `hedged_positions_count` | **Derived** | Hedge-tagged positions |
| `daily_realized_pnl` | **Derived** | Sum closed trades **today** (`journal.db`) |
| `daily_R` | **Derived** | PnL / risk_per_trade |
| `wins_today` / `losses_today` | **Derived** | From same closed set |
| `trades_closed_today` | **Derived** | Count |
| `consecutive_losses_today` | **Derived** | From exit order |
| `open_risk_guardrail` | **UI summary** | Label string |
| `daily_loss_guardrail` | **UI summary** | Label string |
| `sl_coverage_guardrail` | **UI summary** | Label string |

**Not stored:** unrealized PnL per position, full positions list, equity, drawdown, notes, ingestion_batch_id, trade rebuild version.

---

# 7. Calculation Lineage

| Source | Provenance |
|--------|------------|
| Margin | **Kite API** at render time |
| Open risk / SL counts | **`get_exposure_result()`** — Kite positions + gating logic; **session cache** possible |
| Today PnL / R / wins | **`compute_today_summary()`** → **`JournalRepository.get_trades`** closed today; **`date.today()`** for “today” (**may differ from IST snapshot_date**) |
| Guardrails | **Config thresholds** + same derived inputs |

**Reproducibility:**  
- **daily_realized_pnl** in payload **can** be recomputed from **`journal.db`** for that calendar date **if** date logic matches (IST vs local bug risk).  
- **Margin / open_risk** are **not** reproducible later unless you store raw broker payloads or timestamped copies.  
- **No** link to P0 `ingestion_batches` or `stable_trade_id`.

---

# 8. Reliability Assessment

**Good**  
- Single place, simple schema, idempotent per day.  
- Includes useful intraday risk + margin snapshot.  
- Manual vs auto source recorded.  
- **`snapshot_ts`** gives when blob was frozen.

**Fragile / risky**  
- **Overwrite-only** → no intraday history.  
- **JSON blob** → schema drift, hard to query in SQL.  
- **Mixed provenance** (broker + journal + UI labels) in one blob.  
- **`get_trades_closed_today()` uses `date.today()`**; snapshot date is **IST** → **boundary mismatch** for India users if server UTC midnight differs.  
- **Stale exposure** if session not refreshed.  
- **Not analytics-grade** for equity curve (no cumulative equity, no audit trail).

---

# 9. Fit for P1 Analytics

| Question | Answer |
|----------|--------|
| Operational vs analytics? | **Mostly operational / cockpit state** + **derived journal slice for “today”**. |
| Reuse for daily equity / PnL history? | **Poor alone**—only one row/day, overwritten, journal part better served by **`daily_summary`** or a proper **fact table**. |
| Reuse for risk time series? | **Partial**—margin % and open_risk_value are useful **if** you accept point-in-sample only. |
| Mart seed? | **Weak**—needs normalized facts + append or versioned writes. |

**Minimum changes for P1 usefulness**  
- Either **append-only snapshot events** `(snapshot_date, snapshot_ts, payload)` **or** keep daily row but add **`journal_date`** alignment (IST) and **optional `exposure_as_of_utc`**.  
- Split **journal-derived metrics** into **`daily_summary`** (or journal DB facts) and keep blob for **broker-only** intraday metrics—or normalize key columns.  
- Store **`risk_capital`** and **`risk_per_trade`** used in denominator for R reproducibility.

---

# 10. Recommendation

- **Retain** the feature for **what it is**: quick “what did the cockpit look like last time I saved?”  
- **Partially reuse**: concept of **daily IST key** + **manual/auto**; **do not** rely on JSON blob as sole analytics source.  
- **Enhance or replace for P1**: prefer **`daily_summary`**-style **normalized** rows (already exists for yesterday backfill) **plus** optional **append-only intraday samples** if you need margin/risk history.  
- **Do not migrate blob to journal.db** unless you unify “personal app state” DB—separation is OK; **analytics facts** belong with **journal lineage** or a dedicated mart.

**Verdict:** **Partially reuse + enhance**; **replace** blob-as-mart with **facts tables** for P1.

---

# 11. Appendix: File-Level References

| File | Role |
|------|------|
| `risk_dashboard/storage/daily_snapshots.py` | CRUD + `daily_snapshots_v2` DDL |
| `risk_dashboard/storage/daily_summary.py` | `daily_summary` table; journal-based EOD; `ensure_previous_day_snapshot` |
| `risk_dashboard/storage/store.py` | `DB_PATH` |
| `risk_dashboard/ui/app_v2.py` | 💾 Save button → `v2_do_save` |
| `risk_dashboard/ui/v2/control_center.py` | Payload build, autosave, manual save, display |
| `risk_dashboard/ui/v2/data_helpers.py` | `compute_today_summary`, closed trades today |
| `risk_dashboard/ui/widgets/open_exposure.py` | Exposure computation for open risk |

---

*End of assessment.*
