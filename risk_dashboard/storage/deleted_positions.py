"""
Persist position keys that the user has deleted from the dashboard.
Deleted positions are excluded from exposure and the Open Positions table.
A new trade on the same instrument (different qty/entry) has a different key and will appear.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Set

# Same DB as store
DB_PATH = Path.home() / ".kite" / "risk_dashboard.db"


def _get_db_path() -> Path:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    return DB_PATH


@contextmanager
def _get_connection():
    conn = sqlite3.connect(str(_get_db_path()), check_same_thread=False)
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
        CREATE TABLE IF NOT EXISTS deleted_position_keys (
            position_key TEXT PRIMARY KEY,
            deleted_at_utc TEXT NOT NULL
        )
    """)


def build_position_key(
    exchange: str,
    tradingsymbol: str,
    quantity: int,
    entry_price: float,
    product: Optional[str] = None,
) -> str:
    """
    Build a stable key for one position instance.
    Same instrument with different quantity or entry price gets a different key,
    so a new trade will appear until the user deletes it again.
    """
    ex = (exchange or "").strip()
    sym = (tradingsymbol or "").strip()
    prod = (product or "").strip()
    qty = int(quantity)
    try:
        price = round(float(entry_price), 2)
    except (TypeError, ValueError):
        price = 0.0
    return f"{ex}:{sym}:{prod}:{qty}:{price}"


def build_position_key_from_raw(pos: Dict[str, Any]) -> str:
    """Build key from raw Kite position dict (has exchange, tradingsymbol, product, quantity, average_price)."""
    ex = pos.get("exchange", "")
    sym = pos.get("tradingsymbol", "")
    prod = pos.get("product", "")
    qty = pos.get("quantity", 0)
    try:
        qty = int(qty)
    except (TypeError, ValueError):
        qty = 0
    entry = pos.get("average_price") or pos.get("price") or 0
    try:
        entry = float(entry)
    except (TypeError, ValueError):
        entry = 0.0
    return build_position_key(exchange=ex, tradingsymbol=sym, quantity=qty, entry_price=entry, product=prod)


def get_deleted_position_keys() -> Set[str]:
    """Return set of position keys that have been deleted (to filter out from exposure and table)."""
    with _get_connection() as conn:
        _ensure_table(conn)
        rows = conn.execute("SELECT position_key FROM deleted_position_keys").fetchall()
    return {r[0] for r in rows}


def _position_key_normalized(key: str) -> str:
    """
    Product-agnostic form: exchange:symbol:quantity:price (drop product).
    Keys are exchange:symbol:product:quantity:price; product can differ between
    Control Center (positions API) and Journal (trades table).
    """
    parts = key.split(":")
    if len(parts) >= 5:
        return f"{parts[0]}:{parts[1]}:{parts[3]}:{parts[4]}"
    return key


def is_position_key_deleted(position_key: str, deleted_keys: Set[str]) -> bool:
    """True if this position key (or its product-agnostic form) is in the deleted set."""
    if position_key in deleted_keys:
        return True
    norm = _position_key_normalized(position_key)
    return any(_position_key_normalized(k) == norm for k in deleted_keys)


def add_deleted_position(position_key: str) -> None:
    """Record a position as deleted. It will be excluded from calculations and table until a new position (different key) appears."""
    with _get_connection() as conn:
        _ensure_table(conn)
        conn.execute(
            "INSERT OR REPLACE INTO deleted_position_keys (position_key, deleted_at_utc) VALUES (?, ?)",
            (position_key, datetime.now(timezone.utc).isoformat()),
        )


def build_position_key_from_trade_row(trade: Any) -> str:
    """
    Build the same position key from a journal TradeRow (or dict with same fields).
    Must use signed quantity (LONG=positive, SHORT=negative) to match Control Center.
    """
    ex = getattr(trade, "exchange", None) or (trade.get("exchange") if isinstance(trade, dict) else "") or ""
    sym = getattr(trade, "tradingsymbol", None) or (trade.get("tradingsymbol") if isinstance(trade, dict) else "") or ""
    prod = getattr(trade, "product", None) or (trade.get("product") if isinstance(trade, dict) else "") or ""
    qty = getattr(trade, "total_entry_qty", None) or (trade.get("total_entry_qty") if isinstance(trade, dict) else 0) or 0
    try:
        qty = int(qty)
    except (TypeError, ValueError):
        qty = 0
    direction = (getattr(trade, "direction", None) or (trade.get("direction") if isinstance(trade, dict) else "") or "LONG").upper()
    signed_qty = qty if (direction == "LONG") else -qty
    price = getattr(trade, "avg_entry_price", None) or (trade.get("avg_entry_price") if isinstance(trade, dict) else 0) or 0
    try:
        price = float(price)
    except (TypeError, ValueError):
        price = 0.0
    return build_position_key(exchange=ex, tradingsymbol=sym, quantity=signed_qty, entry_price=price, product=prod)


def build_position_key_from_built_trade(built: Any) -> str:
    """
    Build the same position key from a BuiltTrade (order_trade_builder).
    Must use signed quantity (LONG=positive, SHORT=negative) to match Control Center.
    """
    ex = getattr(built, "exchange", "") or ""
    sym = getattr(built, "tradingsymbol", "") or ""
    prod = getattr(built, "product", "") or ""
    qty = getattr(built, "qty_opened", 0) or 0
    try:
        qty = int(qty)
    except (TypeError, ValueError):
        qty = 0
    direction = (getattr(built, "direction", None) or "LONG").upper()
    signed_qty = qty if (direction == "LONG") else -qty
    price = getattr(built, "avg_entry_price", 0) or 0
    try:
        price = float(price)
    except (TypeError, ValueError):
        price = 0.0
    return build_position_key(exchange=ex, tradingsymbol=sym, quantity=signed_qty, entry_price=price, product=prod)
