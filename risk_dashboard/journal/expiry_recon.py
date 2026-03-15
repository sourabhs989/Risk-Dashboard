"""
Expiry-driven reconciliation: auto-close expired derivative trades using
Kite instruments dump as source of truth. Replaces legacy symbol-parsing logic.
"""
from __future__ import annotations

import calendar
import logging
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from risk_dashboard.broker.kite_client import get_positions
from risk_dashboard.journal.repository import JournalRepository

logger = logging.getLogger(__name__)

# Derivative instrument types where expiry matters
EXPIRY_TRACKED_TYPES = {"FUT", "CE", "PE"}
EXPIRY_TRACKED_SEGMENTS = {"NFO", "NFO-FUT", "NFO-OPT", "MCX", "BSE-FUT", "BSE-OPT"}


def is_expiry_tracked_instrument(trade: Any) -> bool:
    """
    True if trade belongs to a derivative type where expiry reconciliation applies.
    Uses instrument_type, segment, and exchange (NFO/MCX are F&O).
    """
    itype = (getattr(trade, "instrument_type", None) or "").strip().upper()
    seg = (getattr(trade, "segment", None) or "").strip().upper()
    ex = (getattr(trade, "exchange", None) or "").strip().upper()
    if itype in EXPIRY_TRACKED_TYPES:
        return True
    if seg in EXPIRY_TRACKED_SEGMENTS:
        return True
    if ex in ("NFO", "MCX"):
        return True
    return False


def get_current_broker_open_symbols(positions: Dict[str, Any]) -> Set[str]:
    """Extract tradingsymbols with non-zero net quantity from Kite positions."""
    out: Set[str] = set()
    if not isinstance(positions, dict):
        return out
    net = positions.get("net", [])
    if not isinstance(net, list):
        return out
    for pos in net:
        if not isinstance(pos, dict):
            continue
        try:
            qty = pos.get("quantity", 0)
            if abs(float(qty)) > 0:
                sym = (pos.get("tradingsymbol") or "").strip()
                if sym:
                    out.add(sym)
        except (TypeError, ValueError):
            continue
    return out


MONTH_MMM = {"JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
             "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12}


def parse_nifty_weekly_expiry(symbol: str) -> Optional[date]:
    """
    Parse expiry from NIFTY weekly option symbol: NIFTY + YY + M + DD.
    Example: NIFTY2630224200PE → 26 (YY), 3 (M), 02 (DD) → 2026-03-02.
    Returns None if not parseable. Used when contract is not in instruments dump.
    """
    if not symbol or not (symbol.strip().upper().startswith("NIFTY")):
        return None
    s = symbol.strip().upper()
    if len(s) < 10:
        return None
    try:
        yy = int(s[5:7])
        m = int(s[7:8])
        dd = int(s[8:10])
        year = 2000 + yy
        return date(year, m, dd)
    except (ValueError, TypeError):
        return None


def parse_monthly_expiry_mmm(symbol: str) -> Optional[date]:
    """
    Parse expiry for monthly options using YY + MMM format (JAN, FEB, MAR, etc).
    Monthly contracts expire on the last day of the month.
    Applies to BANKNIFTY, NIFTY (when MMM present), and similar.
    Example: BANKNIFTY26JAN61300CE → 26 (YY), JAN (M) → 2026-01-31.
    """
    s = (symbol or "").strip().upper()
    if len(s) < 14:
        return None
    # Find MMM: scan for JAN, FEB, MAR, ... after a 2-digit year
    for prefix in ("BANKNIFTY", "NIFTY"):
        if s.startswith(prefix) and len(s) >= len(prefix) + 5:
            try:
                yy = int(s[len(prefix) : len(prefix) + 2])
                mmm = s[len(prefix) + 2 : len(prefix) + 5]
                m = MONTH_MMM.get(mmm)
                if m is None:
                    continue
                year = 2000 + yy
                _, last_day = calendar.monthrange(year, m)
                return date(year, m, last_day)
            except (ValueError, TypeError, IndexError):
                continue
    return None


def parse_expiry_from_symbol(symbol: str) -> Optional[date]:
    """
    Parse expiry from NSE option symbol.
    - NIFTY weekly (YY + M + DD): NIFTY2630224200PE → specific Thursday
    - Monthly (YY + MMM): BANKNIFTY26JAN61300CE → last day of month
    Returns None if not parseable.
    """
    return parse_nifty_weekly_expiry(symbol) or parse_monthly_expiry_mmm(symbol)


def find_matching_net_position(
    journal_trade: Any,
    net_positions: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """
    Check if journal trade has a matching open net position.
    Match by exchange + tradingsymbol.
    """
    if not net_positions:
        return None
    ex = (getattr(journal_trade, "exchange", None) or "").strip()
    sym = (getattr(journal_trade, "tradingsymbol", None) or "").strip()
    if not ex or not sym:
        return None
    for pos in net_positions:
        if not isinstance(pos, dict):
            continue
        if (pos.get("exchange") or "").strip() == ex and (pos.get("tradingsymbol") or "").strip() == sym:
            try:
                qty = int(pos.get("quantity", 0) or 0)
                if qty != 0:
                    return pos
            except (TypeError, ValueError):
                pass
    return None


def reconcile_expired_open_trades(
    kite: Any,
    repo: Optional[JournalRepository] = None,
) -> Dict[str, Any]:
    """
    Run expiry reconciliation: auto-close open derivative trades whose contract
    has expired and no longer appears in broker net positions.

    Returns summary: closed_count, exception_count, metadata_missing_count, notes.
    """
    repo = repo or JournalRepository()
    result = {
        "closed_count": 0,
        "exception_count": 0,
        "metadata_missing_count": 0,
        "skipped_count": 0,
        "notes": [],
    }
    today = date.today()

    try:
        positions = get_positions(kite)
    except Exception as e:
        logger.warning("expiry_recon: could not fetch positions: %s", e)
        result["notes"].append(f"Positions fetch failed: {e}")
        return result

    net_positions = positions.get("net", []) or []
    broker_symbols = get_current_broker_open_symbols(positions)

    open_trades = repo.get_trades(status="OPEN", limit=500)
    for trade in open_trades:
        if getattr(trade, "status", "") != "OPEN":
            continue
        if not is_expiry_tracked_instrument(trade):
            result["skipped_count"] += 1
            continue

        # Expiry detection: A) instrument master first, B) symbol parse fallback for NSE weekly options
        expiry_source: str = "instrument_dump"
        from_symbol_parse = False
        expiry_date_str = getattr(trade, "expiry_date", None) or getattr(trade, "computed_expiry_date", None)
        if not expiry_date_str:
            ex = (getattr(trade, "exchange", None) or "").strip()
            sym_lookup = (getattr(trade, "tradingsymbol", None) or "").strip()
            if ex and sym_lookup:
                inst = repo.get_instrument_by_exchange_symbol(ex, sym_lookup)
                if inst and inst.get("expiry"):
                    exp = inst["expiry"]
                    if hasattr(exp, "isoformat"):
                        expiry_date_str = exp.isoformat()
                    else:
                        expiry_date_str = str(exp)[:10]
                    expiry_source = "instrument_dump"
            if not expiry_date_str and sym_lookup:
                parsed = parse_expiry_from_symbol(sym_lookup)
                if parsed is not None:
                    expiry_date_str = parsed.isoformat()
                    from_symbol_parse = True
                    expiry_source = "symbol_parsed"
            if not expiry_date_str:
                repo.update_trade_recon_fields(
                    trade.id,
                    recon_status="EXPIRY_METADATA_MISSING",
                    recon_notes="Expiry date missing; enrich from instrument master first",
                )
                result["metadata_missing_count"] += 1
                continue

        try:
            expiry_date = date.fromisoformat(str(expiry_date_str)[:10])
        except (ValueError, TypeError):
            result["metadata_missing_count"] += 1
            continue

        if today < expiry_date:
            continue

        sym = (getattr(trade, "tradingsymbol", "") or "").strip()
        if sym in broker_symbols:
            match = find_matching_net_position(trade, net_positions)
            if match:
                repo.update_trade_recon_fields(
                    trade.id,
                    recon_status="EXPIRY_EXCEPTION",
                    recon_notes="Expiry passed but open net position still in broker",
                )
                result["exception_count"] += 1
                logger.info(
                    "expiry_recon: trade %s (%s) past expiry but position still open, not closing",
                    trade.id,
                    sym,
                )
                continue

        # Expiry passed and no matching position -> auto-close (idempotent: only OPEN trades reach here)
        now_utc = datetime.now(timezone.utc).isoformat()
        exit_time_iso = str(expiry_date_str)[:10]
        qty_closed = getattr(trade, "total_entry_qty", 0) or 0
        avg_entry = float(getattr(trade, "avg_entry_price", 0) or 0)
        direction = (getattr(trade, "direction", "LONG") or "LONG").strip().upper()
        if direction == "LONG":
            realized_pnl = (0.0 - avg_entry) * qty_closed
        else:
            realized_pnl = (avg_entry - 0.0) * qty_closed
        close_reason = "EXPIRED_SYMBOL_PARSED" if from_symbol_parse else "EXPIRED"
        try:
            repo.close_trade_as_expired(
                trade_id=trade.id,
                closed_at=now_utc,
                total_exit_qty=qty_closed,
                exit_time=exit_time_iso,
                realized_pnl=realized_pnl,
                closed_reason=close_reason,
            )
            result["closed_count"] += 1
            result["notes"].append(f"Closed trade {trade.id} ({sym}) as expired")
            logger.info(
                "expiry_reconciliation: symbol=%s expiry_source=%s expiry_date=%s trade_id=%s quantity_closed=%s action=closed closed_reason=%s",
                sym, expiry_source, exit_time_iso, trade.id, qty_closed, close_reason,
            )
            # Resolve JOURNAL_OPEN_MISSING_IN_BROKER so suspicious alert disappears
            resolved = repo.resolve_recon_flags_journal_missing_for_position(
                getattr(trade, "exchange", "") or "",
                sym,
                getattr(trade, "product", None),
            )
            if resolved:
                logger.info("expiry_reconciliation: resolved %s recon flag(s) for %s", resolved, sym)
        except Exception as e:
            logger.exception("expiry_recon: failed to close trade %s: %s", trade.id, e)
            result["exception_count"] += 1

    return result


def close_expired_trade_for_symbol(
    tradingsymbol: str,
    repo: Optional[JournalRepository] = None,
) -> Dict[str, Any]:
    """
    Manually close an OPEN trade for one symbol if its contract has expired.
    Uses instrument master first; falls back to NIFTY weekly symbol parsing.
    No broker check (for when contract is gone from instruments dump).
    Returns dict with closed, trade_id, message, expiry_date.
    """
    repo = repo or JournalRepository()
    sym = (tradingsymbol or "").strip()
    if not sym:
        return {"closed": False, "trade_id": None, "message": "No symbol provided", "expiry_date": None}

    open_trades = repo.get_trades(status="OPEN", limit=500)
    trade = next((t for t in open_trades if (t.tradingsymbol or "").strip() == sym), None)
    if not trade:
        return {"closed": False, "trade_id": None, "message": f"No OPEN trade for {sym!r}", "expiry_date": None}

    expiry_date_str = getattr(trade, "expiry_date", None) or getattr(trade, "computed_expiry_date", None)
    if not expiry_date_str:
        inst = repo.get_instrument_by_exchange_symbol(
            getattr(trade, "exchange", "") or "",
            sym,
        )
        if inst and inst.get("expiry"):
            exp = inst["expiry"]
            expiry_date_str = exp.isoformat() if hasattr(exp, "isoformat") else str(exp)[:10]
    if not expiry_date_str:
        parsed = parse_expiry_from_symbol(sym)
        if parsed is not None:
            expiry_date_str = parsed.isoformat()
    if not expiry_date_str:
        return {"closed": False, "trade_id": trade.id, "message": f"Cannot parse expiry for {sym!r}", "expiry_date": None}

    try:
        expiry_date = date.fromisoformat(str(expiry_date_str)[:10])
    except (ValueError, TypeError):
        return {"closed": False, "trade_id": trade.id, "message": f"Invalid expiry date {expiry_date_str!r}", "expiry_date": None}

    if expiry_date >= date.today():
        return {"closed": False, "trade_id": trade.id, "message": f"Expiry {expiry_date} not yet passed", "expiry_date": expiry_date_str}

    now_utc = datetime.now(timezone.utc).isoformat()
    exit_time_iso = str(expiry_date_str)[:10]
    qty_closed = getattr(trade, "total_entry_qty", 0) or 0
    avg_entry = float(getattr(trade, "avg_entry_price", 0) or 0)
    direction = (getattr(trade, "direction", "LONG") or "LONG").strip().upper()
    realized_pnl = (0.0 - avg_entry) * qty_closed if direction == "LONG" else (avg_entry - 0.0) * qty_closed

    repo.close_trade_as_expired(
        trade_id=trade.id,
        closed_at=now_utc,
        total_exit_qty=qty_closed,
        exit_time=exit_time_iso,
        realized_pnl=realized_pnl,
        closed_reason="EXPIRED_SYMBOL_PARSED",
    )
    repo.resolve_recon_flags_journal_missing_for_position(
        getattr(trade, "exchange", "") or "",
        sym,
        getattr(trade, "product", None),
    )
    logger.info(
        "close_expired_trade_for_symbol: symbol=%s trade_id=%s expiry_date=%s quantity=%s action=closed",
        sym, trade.id, exit_time_iso, qty_closed,
    )
    return {"closed": True, "trade_id": trade.id, "message": f"Closed {sym} as expired", "expiry_date": exit_time_iso}


def _cli_main() -> None:
    """CLI: close expired OPEN trade for a symbol. Usage: python -m risk_dashboard.journal.expiry_recon SYMBOL"""
    import argparse
    import sys
    parser = argparse.ArgumentParser(description="Close expired OPEN trade for a symbol (contract not in instruments dump)")
    parser.add_argument("symbol", nargs="?", help="Tradingsymbol (e.g. NIFTY2630224200PE)")
    parser.add_argument("-s", "--symbol", dest="sym", help="Same as positional")
    args = parser.parse_args()
    sym = (args.symbol or args.sym or "").strip()
    if not sym:
        parser.error("Symbol required. Example: python -m risk_dashboard.journal.expiry_recon NIFTY2630224200PE")
    from risk_dashboard.journal.db import init_journal_db
    init_journal_db()
    result = close_expired_trade_for_symbol(sym)
    print(result["message"])
    sys.exit(0 if result["closed"] else 1)


if __name__ == "__main__":
    _cli_main()
