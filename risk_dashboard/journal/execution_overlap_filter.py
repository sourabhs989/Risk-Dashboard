"""
Cross-source de-overlap: exclude kite executions that overlap csv_import for the same event.
Used before rebuild_trades_from_executions so the builder does not double-count.
Does not mutate DB; only filters the list passed to the builder.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any, Dict, List, Set, Tuple

logger = logging.getLogger(__name__)

# Source labels from executions table
SOURCE_CSV_IMPORT = "csv_import"
SOURCE_KITE = "kite"


def _normalize_timestamp(ts: Any) -> str:
    """Normalize timestamp to comparable string (ignore timezone suffix for matching)."""
    if ts is None:
        return ""
    s = str(ts).strip()
    # Keep first 19 chars (YYYY-MM-DDTHH:MM:SS) or strip +00:00 / Z
    for suffix in ("+00:00", "Z", "+05:30"):
        if s.endswith(suffix):
            s = s[: -len(suffix)].strip()
    return s[:19] if len(s) >= 19 else s


def filter_overlapping_kite_executions(
    order_like_list: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Exclude kite rows that overlap csv_import for the same (symbol, timestamp, side).
    Prefer csv_import: when both sources have the same event, only csv_import is passed to the builder.

    Returns (filtered_list, diagnostics).
    diagnostics: total_excluded, by_symbol, excluded_execution_ids.
    """
    csv_import_keys: Set[Tuple[str, str, str]] = set()
    by_symbol_csv: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
    for o in order_like_list:
        source = (o.get("source") or "").strip() or None
        if source != SOURCE_CSV_IMPORT:
            continue
        symbol = (o.get("tradingsymbol") or "").strip()
        ts = _normalize_timestamp(o.get("exchange_timestamp"))
        txn = (o.get("transaction_type") or "").strip().upper()
        if symbol and ts and txn in ("BUY", "SELL"):
            key = (symbol, ts, txn)
            csv_import_keys.add(key)
            by_symbol_csv[symbol].append((ts, txn))

    excluded_ids: List[Any] = []
    by_symbol_excluded: Dict[str, int] = defaultdict(int)
    filtered: List[Dict[str, Any]] = []
    for o in order_like_list:
        source = (o.get("source") or "").strip() or None
        symbol = (o.get("tradingsymbol") or "").strip()
        ts = _normalize_timestamp(o.get("exchange_timestamp"))
        txn = (o.get("transaction_type") or "").strip().upper()
        if source != SOURCE_KITE:
            filtered.append(o)
            continue
        key = (symbol, ts, txn)
        if key in csv_import_keys:
            eid = o.get("execution_id")
            excluded_ids.append(eid)
            by_symbol_excluded[symbol] += 1
            logger.debug(
                "overlap_filter: excluding kite execution_id=%s symbol=%s ts=%s %s",
                eid, symbol, ts, txn,
            )
            continue
        filtered.append(o)

    diagnostics: Dict[str, Any] = {
        "total_excluded": len(excluded_ids),
        "by_symbol": dict(by_symbol_excluded),
        "excluded_execution_ids": excluded_ids,
    }
    if excluded_ids:
        logger.info(
            "overlap_filter: excluded %s kite rows (overlap with csv_import) by_symbol=%s",
            len(excluded_ids), dict(by_symbol_excluded),
        )
    return filtered, diagnostics
