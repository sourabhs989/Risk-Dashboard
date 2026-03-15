"""
Trade enrichment: attach expiry_date and derivative metadata from instrument master.
Runs for new trades and backfill for historical open trades.
"""
from __future__ import annotations

import logging
from typing import Any, List, Optional

from risk_dashboard.journal.repository import JournalRepository

logger = logging.getLogger(__name__)


def enrich_trades_with_expiry_metadata(
    trades: List[Any],
    repo: Optional[JournalRepository] = None,
) -> int:
    """
    For each trade that could be expiry-tracked, look up instrument master and
    set expiry_date, instrument_type, segment, lot_size if missing.
    Returns count of trades enriched.
    """
    repo = repo or JournalRepository()
    enriched = 0
    for trade in trades:
        ex = (getattr(trade, "exchange", None) or "").strip()
        sym = (getattr(trade, "tradingsymbol", None) or "").strip()
        if not ex or not sym:
            continue
        inst = repo.get_instrument_by_exchange_symbol(ex, sym)
        if not inst:
            continue
        expiry_str = (inst.get("expiry") or "").strip()
        if hasattr(inst.get("expiry"), "isoformat"):
            expiry_str = inst["expiry"].isoformat()
        elif inst.get("expiry"):
            expiry_str = str(inst["expiry"])[:10]
        if not expiry_str:
            continue
        updates = {}
        if not getattr(trade, "expiry_date", None):
            updates["expiry_date"] = expiry_str
        if not getattr(trade, "instrument_type", None) and inst.get("instrument_type"):
            updates["instrument_type"] = str(inst["instrument_type"]).strip()
        if not getattr(trade, "segment", None) and inst.get("segment"):
            updates["segment"] = str(inst["segment"]).strip()
        if getattr(trade, "lot_size", None) is None and inst.get("lot_size") is not None:
            try:
                updates["lot_size"] = int(inst["lot_size"])
            except (TypeError, ValueError):
                pass
        if updates:
            repo.update_trade_expiry_metadata(
                trade.id,
                expiry_date=updates.get("expiry_date"),
                instrument_type=updates.get("instrument_type"),
                segment=updates.get("segment"),
                lot_size=updates.get("lot_size"),
            )
            enriched += 1
    return enriched


def backfill_expiry_metadata(repo: Optional[JournalRepository] = None) -> int:
    """
    Scan all open trades, enrich missing expiry metadata from instrument master.
    Only trades that match an instrument with expiry in master get enriched.
    Returns count enriched.
    """
    repo = repo or JournalRepository()
    open_trades = repo.get_trades(status="OPEN", limit=1000)
    return enrich_trades_with_expiry_metadata(open_trades, repo)
