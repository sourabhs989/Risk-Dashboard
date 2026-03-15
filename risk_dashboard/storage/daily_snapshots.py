"""
Daily snapshots V2: one row per calendar day (overwrite by date).
Payload is JSON for extensibility. Used for manual save + 3-hour autosave.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from risk_dashboard.storage.store import DB_PATH

try:
    from zoneinfo import ZoneInfo
    IST = ZoneInfo("Asia/Kolkata")
except ImportError:
    from datetime import timedelta
    IST = timezone(timedelta(hours=5, minutes=30))


def _today_ist() -> str:
    """Current date in India timezone, YYYY-MM-DD."""
    return datetime.now(IST).date().isoformat()


@contextmanager
def _get_connection():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS daily_snapshots_v2 (
            snapshot_date TEXT PRIMARY KEY,
            snapshot_ts TEXT NOT NULL,
            source TEXT NOT NULL,
            version TEXT,
            payload TEXT NOT NULL
        )
    """)


def upsert_snapshot(
    snapshot_date: str,
    payload: Dict[str, Any],
    source: str,
    ts: Optional[str] = None,
) -> None:
    """
    One row per day: insert if missing, else replace payload/snapshot_ts/source.
    snapshot_date: YYYY-MM-DD (user date, e.g. today IST).
    source: "manual" | "auto".
    ts: ISO datetime string (UTC); default now.
    """
    ts = ts or datetime.now(timezone.utc).isoformat()
    version = "v2"
    payload_json = json.dumps(payload)
    with _get_connection() as conn:
        _ensure_table(conn)
        conn.execute(
            """
            INSERT INTO daily_snapshots_v2 (snapshot_date, snapshot_ts, source, version, payload)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(snapshot_date) DO UPDATE SET
                snapshot_ts = excluded.snapshot_ts,
                source = excluded.source,
                payload = excluded.payload
            """,
            (snapshot_date, ts, source, version, payload_json),
        )


def get_snapshot(snapshot_date: str) -> Optional[Dict[str, Any]]:
    """Return row for date if exists. Keys: snapshot_date, snapshot_ts, source, payload (dict)."""
    with _get_connection() as conn:
        _ensure_table(conn)
        row = conn.execute(
            "SELECT snapshot_date, snapshot_ts, source, version, payload FROM daily_snapshots_v2 WHERE snapshot_date = ?",
            (snapshot_date,),
        ).fetchone()
    if not row:
        return None
    out = dict(row)
    out["payload"] = json.loads(row["payload"]) if row["payload"] else {}
    return out


def get_latest_snapshot_for_date(snapshot_date: str) -> Optional[Dict[str, Any]]:
    """Alias for get_snapshot (one row per day, so 'latest' for that day is the row)."""
    return get_snapshot(snapshot_date)
