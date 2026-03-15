"""
Sync service: fetch orders from Kite, filter executed F&O, upsert into executions (idempotent).
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from risk_dashboard.journal.repository import JournalRepository
from risk_dashboard.journal.settings import SYNC_DAYS_BACK

logger = logging.getLogger(__name__)

# Kite order status that indicates full execution
COMPLETE_STATUSES = {"COMPLETE", "FILLED"}

# Kite/Zerodha returns timestamps in IST (India). Naive datetimes are assumed IST.
IST = timezone(timedelta(hours=5, minutes=30))


def _parse_ts(ts: Optional[str]) -> Optional[datetime]:
    if ts is None:
        return None
    # Kite may return a datetime or date object
    if isinstance(ts, datetime):
        return ts
    if isinstance(ts, date) and not isinstance(ts, datetime):
        return datetime.combine(ts, datetime.min.time())
    s = (ts or "").strip()
    if not s:
        return None
    # Normalise Z to +00:00 for strptime/fromisoformat
    s = s.replace("Z", "+00:00")
    try:
        # Python's fromisoformat handles 2026-02-15 09:15:00, 2026-02-15T09:15:00.000, 2026-02-15T09:15:00+05:30, etc.
        try:
            return datetime.fromisoformat(s)
        except ValueError:
            pass
        # Fallback: explicit formats (with and without milliseconds)
        for fmt in (
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%dT%H:%M:%S.%f",
            "%Y-%m-%dT%H:%M:%S.%f%z",
            "%Y-%m-%dT%H:%M:%S%z",
            "%Y-%m-%d %H:%M:%S%z",
            "%Y-%m-%d %H:%M:%S.%f",
        ):
            try:
                return datetime.strptime(s, fmt)
            except ValueError:
                continue
        return None
    except Exception:
        return None


def _to_iso(ts: Optional[datetime]) -> str:
    if ts is None:
        return ""
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.isoformat()


def _order_in_sync_window(order: Dict[str, Any], from_dt: datetime, to_dt: datetime) -> bool:
    """True if order's exchange_timestamp (or order_timestamp) falls in [from_dt, to_dt]. Both in UTC."""
    ts = _parse_ts(order.get("exchange_timestamp") or order.get("order_timestamp"))
    if ts is None:
        return False
    # Kite returns IST; naive datetimes are treated as IST, then converted to UTC for comparison
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=IST)
    ts_utc = ts.astimezone(timezone.utc)
    return from_dt <= ts_utc <= to_dt


def _segment_from_exchange(exchange: str) -> str:
    """Map exchange to segment. NFO, MCX as-is; NSE/BSE to EQ."""
    if exchange in ("NFO", "MCX"):
        return exchange
    if exchange in ("NSE", "BSE"):
        return "EQ"
    return exchange or ""


def sync_executions_from_kite_orders(
    orders: List[Dict[str, Any]],
    repo: Optional[JournalRepository] = None,
    days_back: int = SYNC_DAYS_BACK,
) -> Tuple[int, int]:
    """
    From Kite orders list: filter COMPLETE/FILLED within days_back; no exchange filter.
    Upsert each as one execution (one fill per order at average_price). Idempotent.
    Each run records one ingestion batch; new inserts get ingestion_batch_id.

    Returns (orders_considered, executions_inserted).
    """
    repo = repo or JournalRepository()
    batch_id = repo.create_ingestion_batch("kite_sync")
    now_utc = datetime.now(timezone.utc)
    to_dt = now_utc
    from_dt = now_utc - timedelta(days=days_back)

    inserted = 0
    considered = 0

    try:
        for order in orders:
            if not isinstance(order, dict):
                continue

            status = (order.get("status") or "").strip().upper()
            if status not in COMPLETE_STATUSES:
                continue

            exchange = (order.get("exchange") or "").strip().upper()

            if not _order_in_sync_window(order, from_dt, to_dt):
                continue

            considered += 1
            order_id = str(order.get("order_id", ""))
            exchange_ts = order.get("exchange_timestamp") or order.get("order_timestamp") or ""
            if not exchange_ts:
                logger.debug("sync: skip order %s missing timestamp", order_id)
                continue

            parsed = _parse_ts(exchange_ts)
            exchange_ts_iso = _to_iso(parsed) if parsed else exchange_ts

            tradingsymbol = order.get("tradingsymbol") or ""
            transaction_type = (order.get("transaction_type") or "").strip().upper()
            quantity = order.get("filled_quantity") or order.get("quantity") or 0
            try:
                quantity = int(quantity)
            except (TypeError, ValueError):
                quantity = 0
            if quantity <= 0:
                continue

            price = order.get("average_price") or order.get("price") or 0
            try:
                price = float(price)
            except (TypeError, ValueError):
                price = 0.0

            product = (order.get("product") or "NRML").strip()
            segment = _segment_from_exchange(exchange)

            ok = repo.upsert_execution(
                order_id=order_id,
                exchange_timestamp=exchange_ts_iso,
                tradingsymbol=tradingsymbol,
                exchange=exchange,
                transaction_type=transaction_type,
                quantity=quantity,
                price=price,
                product=product,
                segment=segment,
                instrument_type=order.get("instrument_type"),
                source="kite",
                ingestion_batch_id=batch_id,
            )
            if ok:
                inserted += 1

        logger.info("sync: orders_considered=%s executions_inserted=%s", considered, inserted)
        repo.complete_ingestion_batch(batch_id, "COMPLETED")
    except Exception as e:
        logger.exception("sync: batch failed")
        repo.complete_ingestion_batch(batch_id, "FAILED", notes=str(e)[:500])
        raise
    return considered, inserted
