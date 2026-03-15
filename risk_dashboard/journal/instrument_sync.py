"""
Instrument master sync: download Kite instruments dump, parse, upsert to DB.
Uses Kite Connect v3 GET /instruments as the expiry master source.
"""
from __future__ import annotations

import logging
import os
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from risk_dashboard.journal.db import get_journal_connection

logger = logging.getLogger(__name__)

# Optional: keep failed downloads for debugging (default: false)
DEBUG_KEEP_FAILED_DOWNLOADS = os.environ.get("DEBUG_KEEP_FAILED_DOWNLOADS", "").lower() in ("1", "true", "yes")

# Temp dir for instrument sync (uses OS temp if not set)
TEMP_SYNC_DIR = Path(os.environ.get("TEMP_SYNC_DIR", tempfile.gettempdir())) / "risk_dashboard_instrument_sync"


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _expiry_to_str(val: Any) -> Optional[str]:
    """Convert expiry to ISO date string for storage."""
    if val is None:
        return None
    if isinstance(val, date):
        return val.isoformat()
    if isinstance(val, str):
        s = (val or "").strip()
        return s if s else None
    return str(val) if val else None


def download_instruments_dump(kite: Any) -> List[Dict[str, Any]]:
    """
    Fetch instruments from Kite API. Uses kite.instruments() which returns
    parsed list (SDK handles gzip internally).
    """
    records = kite.instruments()
    if not isinstance(records, list):
        return []
    return records


def parse_instruments_from_records(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Normalize raw instrument records for DB upsert.
    """
    out = []
    for r in records:
        if not isinstance(r, dict):
            continue
        exchange = (r.get("exchange") or "").strip()
        tradingsymbol = (r.get("tradingsymbol") or "").strip()
        if not exchange or not tradingsymbol:
            continue
        expiry = _expiry_to_str(r.get("expiry"))
        try:
            instrument_token = int(r.get("instrument_token") or 0)
        except (TypeError, ValueError):
            instrument_token = 0
        try:
            strike = float(r.get("strike") or 0)
        except (TypeError, ValueError):
            strike = 0.0
        try:
            tick_size = float(r.get("tick_size") or 0)
        except (TypeError, ValueError):
            tick_size = 0.0
        try:
            lot_size = int(r.get("lot_size") or 0)
        except (TypeError, ValueError):
            lot_size = 0
        out.append({
            "exchange": exchange,
            "tradingsymbol": tradingsymbol,
            "instrument_token": instrument_token,
            "name": (r.get("name") or "").strip() or None,
            "segment": (r.get("segment") or "").strip() or None,
            "instrument_type": (r.get("instrument_type") or "").strip() or None,
            "expiry": expiry,
            "strike": strike,
            "tick_size": tick_size,
            "lot_size": lot_size,
        })
    return out


def upsert_instrument_master(normalized: List[Dict[str, Any]], last_synced_at: str) -> tuple[int, int]:
    """Upsert into instrument_master_current. Returns (inserted, updated)."""
    inserted, updated = 0, 0
    with get_journal_connection() as conn:
        for row in normalized:
            cur = conn.execute(
                """
                SELECT id FROM instrument_master_current
                WHERE exchange = ? AND tradingsymbol = ?
                """,
                (row["exchange"], row["tradingsymbol"]),
            ).fetchone()
            if cur:
                conn.execute(
                    """
                    UPDATE instrument_master_current SET
                        instrument_token = ?, name = ?, segment = ?,
                        instrument_type = ?, expiry = ?, strike = ?, tick_size = ?,
                        lot_size = ?, last_synced_at = ?, is_active_in_latest_dump = 1
                    WHERE exchange = ? AND tradingsymbol = ?
                    """,
                    (
                        row["instrument_token"],
                        row["name"],
                        row["segment"],
                        row["instrument_type"],
                        row["expiry"],
                        row["strike"],
                        row["tick_size"],
                        row["lot_size"],
                        last_synced_at,
                        row["exchange"],
                        row["tradingsymbol"],
                    ),
                )
                updated += 1
            else:
                conn.execute(
                    """
                    INSERT INTO instrument_master_current (
                        exchange, tradingsymbol, instrument_token, name, segment,
                        instrument_type, expiry, strike, tick_size, lot_size,
                        last_synced_at, is_active_in_latest_dump
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                    """,
                    (
                        row["exchange"],
                        row["tradingsymbol"],
                        row["instrument_token"],
                        row["name"],
                        row["segment"],
                        row["instrument_type"],
                        row["expiry"],
                        row["strike"],
                        row["tick_size"],
                        row["lot_size"],
                        last_synced_at,
                    ),
                )
                inserted += 1
        # Mark instruments not in this dump as inactive
        conn.execute(
            """
            UPDATE instrument_master_current
            SET is_active_in_latest_dump = 0
            WHERE last_synced_at != ?
            """,
            (last_synced_at,),
        )
    return inserted, updated


def store_instrument_master_snapshot_metadata(
    snapshot_date: str,
    normalized: List[Dict[str, Any]],
) -> int:
    """Store lightweight history for derivatives only. Returns count stored."""
    now = _now_utc()
    count = 0
    with get_journal_connection() as conn:
        for row in normalized:
            if not row.get("expiry"):
                continue
            conn.execute(
                """
                INSERT INTO instrument_master_history (
                    snapshot_date, exchange, tradingsymbol, instrument_token,
                    segment, instrument_type, expiry, lot_size, strike, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_date,
                    row["exchange"],
                    row["tradingsymbol"],
                    row["instrument_token"],
                    row["segment"],
                    row["instrument_type"],
                    row["expiry"],
                    row["lot_size"],
                    row["strike"],
                    now,
                ),
            )
            count += 1
    return count


def log_sync_job(
    job_name: str,
    run_started_at: str,
    run_status: str,
    records_processed: int = 0,
    records_inserted: int = 0,
    records_updated: int = 0,
    errors_count: int = 0,
    notes: Optional[str] = None,
) -> None:
    """Write sync job log entry."""
    now = _now_utc()
    with get_journal_connection() as conn:
        conn.execute(
            """
            INSERT INTO sync_job_log (
                job_name, run_started_at, run_completed_at, run_status,
                records_processed, records_inserted, records_updated,
                errors_count, notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job_name,
                run_started_at,
                now,
                run_status,
                records_processed,
                records_inserted,
                records_updated,
                errors_count,
                notes or None,
                now,
            ),
        )


def run_daily_instrument_sync(kite: Any) -> Dict[str, Any]:
    """
    Full instrument sync pipeline. Fetches from Kite, parses, upserts, stores history.
    Returns summary dict with counts and status.
    """
    job_name = "instrument_master_sync"
    run_started = _now_utc()
    result = {
        "status": "FAILED",
        "records_processed": 0,
        "records_inserted": 0,
        "records_updated": 0,
        "history_stored": 0,
        "error": None,
    }
    temp_path: Optional[Path] = None

    try:
        records = download_instruments_dump(kite)
        if not records:
            result["error"] = "No instruments returned from Kite API"
            log_sync_job(job_name, run_started, "FAILED", notes=result["error"])
            return result

        normalized = parse_instruments_from_records(records)
        result["records_processed"] = len(normalized)

        snapshot_date = date.today().isoformat()
        inserted, updated = upsert_instrument_master(normalized, run_started)
        result["records_inserted"] = inserted
        result["records_updated"] = updated

        history_count = store_instrument_master_snapshot_metadata(snapshot_date, normalized)
        result["history_stored"] = history_count

        result["status"] = "SUCCESS"
        log_sync_job(
            job_name,
            run_started,
            "SUCCESS",
            records_processed=len(normalized),
            records_inserted=inserted,
            records_updated=updated,
        )
        logger.info(
            "instrument_sync: processed=%s inserted=%s updated=%s history=%s",
            len(normalized),
            inserted,
            updated,
            history_count,
        )
    except Exception as e:
        result["error"] = str(e)
        logger.exception("instrument_sync failed: %s", e)
        log_sync_job(
            job_name,
            run_started,
            "FAILED",
            errors_count=1,
            notes=str(e),
        )
    return result


def last_instrument_sync_date() -> Optional[str]:
    """Return date (YYYY-MM-DD) of last successful instrument sync, or None."""
    try:
        with get_journal_connection() as conn:
            row = conn.execute(
                """
                SELECT run_started_at FROM sync_job_log
                WHERE job_name = 'instrument_master_sync' AND run_status = 'SUCCESS'
                ORDER BY run_started_at DESC LIMIT 1
                """
            ).fetchone()
            if row and row["run_started_at"]:
                return str(row["run_started_at"])[:10]
    except Exception:
        pass
    return None


def should_run_instrument_sync_today() -> bool:
    """True if we haven't run a successful instrument sync today."""
    from datetime import date
    last = last_instrument_sync_date()
    today = date.today().isoformat()
    return last != today


def cleanup_stale_temp_files(max_age_hours: int = 24) -> int:
    """Remove temp files older than max_age_hours. Returns count removed."""
    if not TEMP_SYNC_DIR.exists():
        return 0
    count = 0
    cutoff = datetime.now(timezone.utc).timestamp() - max_age_hours * 3600
    for f in TEMP_SYNC_DIR.iterdir():
        if f.is_file() and f.stat().st_mtime < cutoff:
            try:
                f.unlink()
                count += 1
            except OSError:
                pass
    return count
