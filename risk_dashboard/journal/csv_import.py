"""
Import executions from CSV or XLSX (e.g. Zerodha trade book / order report) for historic backfill.
Kite API only returns current day; use this to load past trades from downloaded reports.
"""
from __future__ import annotations

import csv
import io
import logging
import re
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from risk_dashboard.journal.repository import JournalRepository
from risk_dashboard.journal.settings import JOURNAL_DB_PATH

logger = logging.getLogger(__name__)


def xlsx_to_csv_string(xlsx_bytes: bytes) -> str:
    """
    Read first sheet of an Excel file and return equivalent CSV string (first row = header).
    Allows the same import logic to work for both CSV and XLSX.
    """
    try:
        import openpyxl
    except ImportError:
        raise ImportError("openpyxl is required for XLSX upload. Install with: pip install openpyxl")
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), read_only=True, data_only=True)
    sheet = wb.active
    if sheet is None:
        return ""
    rows = list(sheet.iter_rows(values_only=True))
    wb.close()
    if not rows:
        return ""
    out = io.StringIO()
    writer = csv.writer(out)
    # Header
    writer.writerow([str(h) if h is not None else "" for h in rows[0]])
    # Data rows: convert cells to string for consistent parsing
    for r in rows[1:]:
        writer.writerow([str(c) if c is not None else "" for c in r])
    return out.getvalue()


# Flexible column name mapping: CSV header -> our internal key
# Kite tradebook columns: trade_id, order_id, order_execution_time, symbol, trade_type, quantity, price, exchange
COLUMN_ALIASES = {
    "trade_id": ["trade_id", "trade id", "tradeid", "Trade ID", "fill_id", "fill id"],
    "order_id": ["order_id", "order id", "orderid", "Order ID", "order no"],
    "exchange_timestamp": [
        "exchange_timestamp", "order_timestamp", "order_execution_time", "order execution time",
        "order time", "order time (ist)", "trade date", "trade time", "date", "time", "timestamp",
        "order date", "exchange timestamp", "fill_timestamp", "fill time", "Trade Date", "Settlement Date",
        "trade date", "settlement date", "execution time", "Time", "Date", "Order Time",
    ],
    "date_only": ["trade date", "Trade Date", "date", "Date", "order date", "Order Date", "Settlement Date"],
    "time_only": ["time", "Time", "trade time", "order time", "Order Time", "fill time"],
    "tradingsymbol": ["tradingsymbol", "trading symbol", "symbol", "instrument", "Trading Symbol", "Symbol", "Instrument"],
    "exchange": ["exchange", "Exchange", "segment", "Segment", "Exchange Name"],
    "transaction_type": ["transaction_type", "transaction type", "trade_type", "type", "side", "buy/sell", "Transaction Type", "Buy/Sell", "Trade Type", "Order Type"],
    "quantity": ["quantity", "filled_quantity", "filled quantity", "qty", "Quantity", "filled qty", "Qty", "Volume"],
    "price": ["price", "average_price", "average price", "fill price", "Price", "avg price", "Gross Rate", "Net Rate", "Rate", "Fill Price"],
    "product": ["product", "Product", "order type", "product type", "Product Type"],
}


def _normalize_header(h: str) -> str:
    h = str(h).strip()
    if h.startswith("\ufeff"):
        h = h[1:]
    return h.lower().replace(" ", "_").replace("-", "_")


def _find_column(row: Dict[str, str], aliases: List[str]) -> Optional[str]:
    """Return value from row for first matching column (case-insensitive, normalized)."""
    keys_lower = {_normalize_header(k): k for k in row.keys()}
    for a in aliases:
        an = _normalize_header(a)
        if an in keys_lower:
            val = row.get(keys_lower[an], "")
            if val is None:
                return None
            return str(val).strip() or None
    return None


def _parse_ts_csv(val: str) -> Optional[str]:
    """Parse CSV timestamp to ISO string. Handles 'DD-MM-YYYY HH:MM:SS', 'YYYY-MM-DD', Excel serial, etc."""
    if val is None:
        return None
    val = str(val).strip()
    if not val:
        return None
    # Excel serial date (days since 1899-12-30)
    try:
        n = float(val)
        if n > 30000:  # rough: 1982+
            from datetime import timedelta
            base = datetime(1899, 12, 30, tzinfo=timezone.utc)
            dt = base + timedelta(days=n)
            return dt.isoformat()
    except (ValueError, TypeError):
        pass
    # Try ISO first
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        return dt.isoformat()
    except ValueError:
        pass
    # DD-MM-YYYY or DD/MM/YYYY
    for sep in ["-", "/", " "]:
        m = re.match(r"(\d{1,2})" + re.escape(sep) + r"(\d{1,2})" + re.escape(sep) + r"(\d{4})(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?)?", val)
        if m:
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            h = int(m.group(4)) if m.group(4) else 0
            mi = int(m.group(5)) if m.group(5) else 0
            s = int(m.group(6)) if m.group(6) else 0
            try:
                dt = datetime(y, mo, d, h, mi, s, tzinfo=timezone.utc)
                return dt.isoformat()
            except ValueError:
                pass
    # YYYY-MM-DD
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?)?", val)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        h = int(m.group(4)) if m.group(4) else 0
        mi = int(m.group(5)) if m.group(5) else 0
        s = int(m.group(6)) if m.group(6) else 0
        try:
            dt = datetime(y, mo, d, h, mi, s, tzinfo=timezone.utc)
            return dt.isoformat()
        except ValueError:
            pass
    return val  # fallback: store as-is


def _is_full_timestamp(iso_val: str) -> bool:
    """True if value looks like a full date or datetime (not time-only like 09:15:00)."""
    if not iso_val or len(iso_val) < 10:
        return False
    # Has a date part (YYYY-MM-DD or similar)
    if "-" in iso_val and iso_val.replace("-", "").replace(":", "").replace("T", "").split("+")[0].replace(".", "").isdigit():
        return True
    return False


def _get_timestamp_from_row(row: Dict[str, str]) -> Optional[str]:
    """Get ISO timestamp from row: single column first, else date + time columns combined."""
    ts_raw = _find_column(row, COLUMN_ALIASES["exchange_timestamp"])
    if ts_raw:
        parsed = _parse_ts_csv(ts_raw)
        if parsed and _is_full_timestamp(parsed):
            return parsed
    date_val = _find_column(row, COLUMN_ALIASES["date_only"])
    time_val = _find_column(row, COLUMN_ALIASES["time_only"])
    if date_val and time_val:
        combined = f"{date_val.strip()} {time_val.strip()}"
        return _parse_ts_csv(combined)
    if date_val:
        return _parse_ts_csv(date_val)
    return None


def import_executions_from_csv(
    csv_content: str | io.StringIO,
    repo: Optional[JournalRepository] = None,
    skip_headers: int = 0,
    progress_callback: Optional[Callable[[int, int, int], None]] = None,
    file_name: Optional[str] = None,
) -> Tuple[int, int, List[str], Dict[str, Any]]:  # (parsed, inserted, errors, debug_info)
    """
    Parse CSV and upsert rows into executions. Idempotent: duplicate rows are skipped.
    No exchange filter; all rows are considered.

    Duplicate = same (order_id, exchange_timestamp, transaction_type, quantity, price)
    already in DB—whether from this file (re-upload) or from an earlier import (overlapping
    historic file). Those rows are counted as skipped_duplicate.

    Returns (rows_parsed, rows_inserted, errors, debug_info).
    debug_info: column_headers, first_row_sample, skipped_no_date, skipped_bad_txn, skipped_bad_qty
    """
    repo = repo or JournalRepository()
    db_path = str(JOURNAL_DB_PATH.resolve())
    logger.info("csv_import: starting db_path=%s", db_path)
    batch_id = repo.create_ingestion_batch("csv_import", file_name=file_name)
    if isinstance(csv_content, str):
        csv_content = io.StringIO(csv_content)
    reader = csv.DictReader(csv_content)
    rows = list(reader)
    logger.info("csv_import: file parsed rows=%s", len(rows))
    inserted = 0
    errors: List[str] = []
    debug = {
        "column_headers": list(rows[0].keys()) if rows else [],
        "first_row_sample": dict(rows[0]) if rows else {},
        "skipped_no_date": 0,
        "skipped_bad_txn": 0,
        "skipped_bad_qty": 0,
        "skipped_qty_zero": 0,
        "skipped_duplicate": 0,
        "skipped_error": 0,
    }

    # For rows without trade_id: track composite occurrences so multiple fills (same order_id, ts, txn, qty, price) get distinct order_ids
    key_occurrence: Dict[Tuple[str, str, str, int, float], int] = {}

    for i, row in enumerate(rows):
        if skip_headers and i < skip_headers:
            continue
        if not isinstance(row, dict):
            continue
        if progress_callback:
            progress_callback(i + 1, len(rows), inserted)
        trade_id_raw = _find_column(row, COLUMN_ALIASES["trade_id"])
        trade_id_val = (trade_id_raw or "").strip() or None
        order_id_raw = _find_column(row, COLUMN_ALIASES["order_id"]) or f"csv_{i}"
        exchange_ts_iso = _get_timestamp_from_row(row)
        if not exchange_ts_iso:
            debug["skipped_no_date"] += 1
            ts_raw = _find_column(row, COLUMN_ALIASES["exchange_timestamp"]) or _find_column(row, COLUMN_ALIASES["date_only"])
            errors.append(f"Row {i+1}: missing or invalid date/time (value: {repr(ts_raw)[:50]})")
            continue
        tradingsymbol = (_find_column(row, COLUMN_ALIASES["tradingsymbol"]) or "").strip()
        # Normalize symbol: remove spaces so "NAUKRI 26 FEB FUT" matches "NAUKRI26FEBFUT"
        tradingsymbol = re.sub(r"\s+", "", tradingsymbol) or ""
        if not tradingsymbol:
            errors.append(f"Row {i+1}: missing tradingsymbol")
            continue
        exchange_raw = (_find_column(row, COLUMN_ALIASES["exchange"]) or "").strip().upper()
        # Zerodha tradebook: exchange=NSE, segment=FO for F&O → store as NFO for consistency with Kite
        segment_val = (_find_column(row, ["segment", "Segment"]) or "").strip().upper()
        if exchange_raw in ("F&O", "FO", "FNO", "FUTURES", "OPTIONS") or segment_val in ("F&O", "FO", "FNO", "FUTURES", "OPTIONS"):
            exchange = "NFO"
        elif exchange_raw in ("NSE", "BSE") and segment_val in ("F&O", "FO", "FNO", "FUTURES", "OPTIONS"):
            exchange = "NFO"
        else:
            exchange = exchange_raw or "NSE"
        txn = (_find_column(row, COLUMN_ALIASES["transaction_type"]) or "").strip().upper()
        if txn not in ("BUY", "SELL"):
            if "buy" in (txn or "").lower():
                txn = "BUY"
            elif "sell" in (txn or "").lower():
                txn = "SELL"
            else:
                debug["skipped_bad_txn"] += 1
                errors.append(f"Row {i+1}: invalid transaction_type '{txn}'")
                continue
        qty_val = _find_column(row, COLUMN_ALIASES["quantity"])
        try:
            quantity = int(float(qty_val)) if qty_val else 0
        except (ValueError, TypeError):
            debug["skipped_bad_qty"] += 1
            errors.append(f"Row {i+1}: invalid quantity '{qty_val}'")
            continue
        if quantity <= 0:
            debug["skipped_qty_zero"] += 1
            continue
        price_val = _find_column(row, COLUMN_ALIASES["price"])
        try:
            price = float(price_val) if price_val else 0.0
        except (ValueError, TypeError):
            price = 0.0
        product = (_find_column(row, COLUMN_ALIASES["product"]) or "NRML").strip().upper() or "NRML"
        segment = exchange

        # When trade_id present: use it as primary identity (each fill unique). Else: legacy composite with key_occurrence
        if trade_id_val:
            order_id = order_id_raw
        else:
            key = (order_id_raw, exchange_ts_iso, txn, quantity, price)
            key_occurrence[key] = key_occurrence.get(key, 0) + 1
            occ = key_occurrence[key]
            order_id = order_id_raw if occ == 1 else f"{order_id_raw}_{occ - 1}"

        try:
            ok = repo.upsert_execution(
                order_id=order_id,
                exchange_timestamp=exchange_ts_iso,
                tradingsymbol=tradingsymbol,
                exchange=exchange,
                transaction_type=txn,
                quantity=quantity,
                price=price,
                product=product,
                segment=segment,
                instrument_type=None,
                source="csv_import",
                trade_id=trade_id_val,
                ingestion_batch_id=batch_id,
            )
            if ok:
                inserted += 1
            else:
                debug["skipped_duplicate"] += 1
        except Exception as e:
            debug["skipped_error"] += 1
            errors.append(f"Row {i+1}: {e}")

    if progress_callback:
        progress_callback(len(rows), len(rows), inserted)
    logger.info(
        "csv_import: db_path=%s parsed=%s inserted=%s skipped_duplicate=%s errors=%s",
        db_path, len(rows), inserted, debug.get("skipped_duplicate", 0), len(errors),
    )
    try:
        repo.complete_ingestion_batch(
            batch_id,
            "FAILED" if errors and inserted == 0 and len(rows) > 0 else "COMPLETED",
            notes=f"inserted={inserted} errors={len(errors)}"[:500],
        )
    except Exception:
        logger.exception("csv_import: complete batch")
    return len(rows), inserted, errors, debug
