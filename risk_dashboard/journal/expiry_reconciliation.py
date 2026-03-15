"""
DEPRECATED: Legacy expiry reconciliation using symbol parsing.
Replaced by risk_dashboard.journal.expiry_recon (Kite instruments dump as source of truth).
This module is kept for reference and parse_expiry_date tests; not used by Journal V2.

Expiry reconciliation: detect trades that remain OPEN in our ledger but the contract
has expired (no exit order). Flag as PENDING_EXPIRED; only close after user confirmation.

ACCEPTANCE CHECKLIST (in comments at bottom):
- Trades only move to CLOSED after user confirm
- Only flagged when today > expiry AND symbol not in broker positions AND no exit
- Monthly rule configurable
- UI shows candidates separately and journal counts make sense
"""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from risk_dashboard.storage.store import get_config


# Parse types for audit
PARSE_WEEKLY_5 = "weekly_5"   # YYMDD (5 digits)
PARSE_WEEKLY_6 = "weekly_6"   # YYMMDD (6 digits)
PARSE_MONTHLY = "monthly"     # YYMMM (e.g. 26FEB)
PARSE_MANUAL = "manual_override"

WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def get_expiry_settings() -> Dict[str, Any]:
    """Read expiry config from store (section expiry_reconciliation)."""
    weekday = get_config("expiry_reconciliation", "monthly_expiry_weekday", "Tuesday")
    if isinstance(weekday, str):
        weekday = (weekday or "Tuesday").strip() or "Tuesday"
    rule = get_config("expiry_reconciliation", "monthly_expiry_rule", True)
    if rule is None:
        rule = True
    return {"monthly_expiry_weekday": weekday, "monthly_expiry_rule": bool(rule)}


def weekday_name_to_int(name: str) -> int:
    """Monday=0, Tuesday=1, ..., Sunday=6."""
    s = (name or "Tuesday").strip()
    for i, n in enumerate(WEEKDAY_NAMES):
        if n.lower() == s.lower():
            return i
    return 1  # default Tuesday


def compute_last_weekday_of_month(year: int, month: int, weekday_int: int) -> date:
    """Last occurrence of weekday (0=Mon..6=Sun) in the given month."""
    last_day = calendar.monthrange(year, month)[1]
    d = date(year, month, last_day)
    # go back until we hit the target weekday
    while d.weekday() != weekday_int:
        d = d.replace(day=d.day - 1)
    return d


def parse_expiry_date(symbol: str, settings: Optional[Dict[str, Any]] = None) -> Tuple[Optional[date], Optional[str]]:
    """
    Parse expiry date from symbol. Returns (expiry_date, parse_type) or (None, None).

    Weekly-style (digits after underlying):
    - 6 digits YYMMDD: e.g. NIFTY26121725400CE -> 2026-12-17
    - 5 digits YYMDD:  e.g. NIFTY2621725400CE  -> 2026-02-17 (M=2, DD=17)

    Monthly-style: NIFTY26FEB25700CE -> last Tuesday of Feb 2026 (configurable).
    """
    if not symbol or not isinstance(symbol, str):
        return (None, None)
    symbol = symbol.strip()
    settings = settings or get_expiry_settings()

    # Extract digit block after leading letters (underlying prefix)
    match = re.match(r"^[A-Z]+(\d{5,6})", symbol, re.IGNORECASE)
    if match:
        digits = match.group(1)
        if len(digits) == 6:
            yy, mm, dd = int(digits[0:2]), int(digits[2:4]), int(digits[4:6])
            if 1 <= mm <= 12 and 1 <= dd <= 31:
                try:
                    year = 2000 + yy
                    return (date(year, mm, dd), PARSE_WEEKLY_6)
                except ValueError:
                    pass
        if len(digits) >= 5:
            yy = int(digits[0:2])
            m = int(digits[2:3])
            dd = int(digits[3:5])
            if 1 <= m <= 9 and 1 <= dd <= 31:
                try:
                    year = 2000 + yy
                    return (date(year, m, dd), PARSE_WEEKLY_5)
                except ValueError:
                    pass

    # Monthly: e.g. NIFTY26FEB25700CE -> 26 = YY, FEB = month
    monthly_match = re.match(r"^[A-Z]+(\d{2})(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)", symbol, re.IGNORECASE)
    if monthly_match:
        yy = int(monthly_match.group(1))
        month_str = monthly_match.group(2).upper()
        months = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
        if month_str in months:
            month = months.index(month_str) + 1
            year = 2000 + yy
            if settings.get("monthly_expiry_rule", True):
                weekday_int = weekday_name_to_int(settings.get("monthly_expiry_weekday", "Tuesday"))
                exp = compute_last_weekday_of_month(year, month, weekday_int)
                return (exp, PARSE_MONTHLY)
            else:
                # fallback: last day of month
                last = calendar.monthrange(year, month)[1]
                return (date(year, month, last), PARSE_MONTHLY)
    return (None, None)


def get_current_broker_open_symbols(positions: Dict[str, Any]) -> set:
    """
    Extract set of tradingsymbols that are currently open from Kite positions dict.
    positions: raw from kite.positions() with 'net' key.
    """
    out = set()
    if not isinstance(positions, dict):
        return out
    net = positions.get("net", [])
    if not isinstance(net, list):
        return out
    for pos in net:
        if not isinstance(pos, dict):
            continue
        qty = pos.get("quantity", 0)
        try:
            if abs(float(qty)) > 0:
                sym = pos.get("tradingsymbol", "").strip()
                if sym:
                    out.add(sym)
        except (TypeError, ValueError):
            continue
    return out


def detect_expired_trade_candidates(
    open_trades: List[Any],
    broker_symbols: set,
    today: date,
    settings: Optional[Dict[str, Any]] = None,
    repo: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """
    Among open_trades, find those that are likely expired and flag them.
    Conditions (all required): today > computed_expiry_date; no exit in DB; symbol not in broker.
    Updates trade to PENDING_EXPIRED and inserts/updates candidate row. Does NOT close.
    Returns list of candidate records (for UI).
    """
    from risk_dashboard.journal.repository import JournalRepository
    settings = settings or get_expiry_settings()
    repo = repo or JournalRepository()

    for trade in open_trades:
        # Only consider trades that are still OPEN (never flag CLOSED or already PENDING_EXPIRED)
        if getattr(trade, "status", "") != "OPEN":
            continue
        symbol = getattr(trade, "tradingsymbol", "").strip()
        if not symbol:
            continue
        if symbol in broker_symbols:
            continue
        exit_time = getattr(trade, "exit_time", None)
        if exit_time and str(exit_time).strip():
            continue
        total_exit_qty = getattr(trade, "total_exit_qty", 0) or 0
        if int(total_exit_qty) >= int(getattr(trade, "total_entry_qty", 0) or 0):
            continue

        expiry_date, parse_type = parse_expiry_date(symbol, settings)
        if expiry_date is None:
            continue
        if today <= expiry_date:
            continue

        # Already PENDING_EXPIRED with same expiry? Skip duplicate candidate
        existing = getattr(trade, "computed_expiry_date", None)
        if existing and existing == expiry_date.isoformat() and getattr(trade, "status", "") == "PENDING_EXPIRED":
            continue

        trade_id = getattr(trade, "id", None)
        if not trade_id:
            continue

        existing_candidate = repo.get_expiry_candidate_by_trade_id(trade_id, "PENDING")
        if not existing_candidate:
            repo.update_trade_expiry_fields(
                trade_id,
                status="PENDING_EXPIRED",
                computed_expiry_date=expiry_date.isoformat(),
                expiry_parse_type=parse_type or "",
            )
            reason = f"Expired ({parse_type or 'unknown'})"
            try:
                repo.insert_expiry_candidate(trade_id, expiry_date.isoformat(), reason, parse_type)
            except Exception:
                pass
    return repo.get_expiry_candidates("PENDING")


def confirm_close_expired_trade(
    trade_id: int,
    candidate_id: Optional[int] = None,
    repo: Optional[Any] = None,
) -> None:
    """
    Set trade to CLOSED with closed_reason=EXPIRED, closed_at=now.
    Optionally set avg_exit_price=0 and exit_time to expiry EOD or now.
    Mark candidate as CONFIRMED.
    """
    from risk_dashboard.journal.repository import JournalRepository
    repo = repo or JournalRepository()
    now = datetime.now(timezone.utc).isoformat()
    repo.update_trade_expiry_fields(
        trade_id,
        status="CLOSED",
        closed_reason="EXPIRED",
        closed_at=now,
        exit_time=now,
        avg_exit_price=0.0,
    )
    if candidate_id is not None:
        repo.update_expiry_candidate_status(candidate_id, "CONFIRMED", notes="User confirmed close")


# -----------------------------------------------------------------------------
# ACCEPTANCE CHECKLIST
# -----------------------------------------------------------------------------
# - Trades only move to CLOSED after user confirm (confirm_close_expired_trade).
# - Only flagged when today > expiry AND symbol not in broker positions AND no exit.
# - Monthly rule configurable (monthly_expiry_weekday, monthly_expiry_rule in settings).
# - UI shows candidates separately; journal open count excludes CLOSED and can exclude PENDING_EXPIRED.
