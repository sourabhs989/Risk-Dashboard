"""
Suspicious Reconciliation Detection: continuous health monitor for broker vs journal.

Compares broker net positions (Kite API) with journal open positions.
Detection-only; does not auto-fix. Flags auto-resolve when state matches.
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from risk_dashboard.broker.kite_client import get_positions
from risk_dashboard.journal.db import get_journal_connection
from risk_dashboard.journal.repository import JournalRepository

logger = logging.getLogger(__name__)

FLAG_BROKER_MISSING = "BROKER_OPEN_MISSING_IN_JOURNAL"
FLAG_JOURNAL_MISSING = "JOURNAL_OPEN_MISSING_IN_BROKER"
FLAG_QUANTITY_MISMATCH = "QUANTITY_MISMATCH"
SEVERITY_HIGH = "HIGH"
STATUS_OPEN = "OPEN"
STATUS_RESOLVED = "RESOLVED"


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class NormalizedPosition:
    exchange: str
    tradingsymbol: str
    product: str
    quantity: int
    direction: str  # LONG | SHORT


def _position_key(exchange: str, tradingsymbol: str, product: str) -> str:
    return f"{exchange}|{tradingsymbol}|{product or ''}"


def load_broker_positions(kite: Any) -> Dict[str, NormalizedPosition]:
    """
    Load broker net positions, filter quantity != 0.
    Returns dict keyed by (exchange, tradingsymbol, product).
    """
    try:
        positions = get_positions(kite)
    except Exception as e:
        logger.warning("recon: broker positions fetch failed: %s", e)
        return {}
    net = positions.get("net") or []
    out: Dict[str, NormalizedPosition] = {}
    for pos in net:
        if not isinstance(pos, dict):
            continue
        try:
            qty = int(pos.get("quantity", 0) or 0)
        except (TypeError, ValueError):
            continue
        if qty == 0:
            continue
        ex = (pos.get("exchange") or "").strip()
        sym = (pos.get("tradingsymbol") or "").strip()
        prod = (pos.get("product") or "").strip()
        if not ex or not sym:
            continue
        direction = "LONG" if qty > 0 else "SHORT"
        key = _position_key(ex, sym, prod)
        out[key] = NormalizedPosition(
            exchange=ex,
            tradingsymbol=sym,
            product=prod,
            quantity=abs(qty),
            direction=direction,
        )
    return out


def load_journal_positions(repo: Optional[JournalRepository] = None) -> Tuple[Dict[str, NormalizedPosition], Dict[str, List[int]]]:
    """
    Load journal open positions, aggregate by (exchange, tradingsymbol, product).
    Returns (positions_dict, source_trade_ids_by_key).
    """
    repo = repo or JournalRepository()
    open_trades = repo.get_open_trades()
    agg: Dict[str, int] = defaultdict(int)
    trade_ids: Dict[str, List[int]] = defaultdict(list)
    for t in open_trades:
        ex = (getattr(t, "exchange", None) or "").strip()
        sym = (getattr(t, "tradingsymbol", None) or "").strip()
        prod = (getattr(t, "product", None) or "").strip()
        if not ex or not sym:
            continue
        net_qty = int(getattr(t, "net_quantity", 0) or 0)
        direction = (getattr(t, "direction", None) or "LONG").upper()
        signed = net_qty if direction == "LONG" else -net_qty
        key = _position_key(ex, sym, prod)
        agg[key] += signed
        tid = getattr(t, "id", None)
        if tid is not None:
            trade_ids[key].append(int(tid))
    out: Dict[str, NormalizedPosition] = {}
    for key, signed_qty in agg.items():
        if signed_qty == 0:
            continue
        parts = key.split("|")
        ex, sym = parts[0], parts[1]
        prod = parts[2] if len(parts) > 2 else ""
        direction = "LONG" if signed_qty > 0 else "SHORT"
        out[key] = NormalizedPosition(
            exchange=ex,
            tradingsymbol=sym,
            product=prod,
            quantity=abs(signed_qty),
            direction=direction,
        )
    return out, {k: list(v) for k, v in trade_ids.items()}


def _snapshot(pos: NormalizedPosition) -> Dict[str, Any]:
    return {
        "exchange": pos.exchange,
        "tradingsymbol": pos.tradingsymbol,
        "product": pos.product,
        "quantity": pos.quantity,
        "direction": pos.direction,
    }


def compare_positions(
    broker: Dict[str, NormalizedPosition],
    journal: Dict[str, NormalizedPosition],
    journal_trade_ids: Dict[str, List[int]],
) -> List[Dict[str, Any]]:
    """
    Compare broker vs journal. Returns list of mismatch dicts.
    Uses exchange+tradingsymbol+product for match; fallback to exchange+tradingsymbol if product missing.
    """
    mismatches: List[Dict[str, Any]] = []
    all_keys: Set[str] = set(broker.keys()) | set(journal.keys())
    for key in all_keys:
        b_pos = broker.get(key)
        j_pos = journal.get(key)
        parts = key.split("|")
        ex, sym = parts[0], parts[1]
        prod = parts[2] if len(parts) > 2 else ""
        source_ids = journal_trade_ids.get(key, [])
        if b_pos is None and j_pos is not None:
            mismatches.append({
                "flag_type": FLAG_JOURNAL_MISSING,
                "severity": SEVERITY_HIGH,
                "exchange": ex,
                "tradingsymbol": sym,
                "product": prod or None,
                "broker_quantity": None,
                "journal_quantity": j_pos.quantity,
                "broker_direction": None,
                "journal_direction": j_pos.direction,
                "source_trade_ids": source_ids,
                "broker_snapshot": None,
                "journal_snapshot": _snapshot(j_pos),
            })
        elif b_pos is not None and j_pos is None:
            mismatches.append({
                "flag_type": FLAG_BROKER_MISSING,
                "severity": SEVERITY_HIGH,
                "exchange": ex,
                "tradingsymbol": sym,
                "product": prod or None,
                "broker_quantity": b_pos.quantity,
                "journal_quantity": None,
                "broker_direction": b_pos.direction,
                "journal_direction": None,
                "source_trade_ids": [],
                "broker_snapshot": _snapshot(b_pos),
                "journal_snapshot": None,
            })
        elif b_pos is not None and j_pos is not None:
            if b_pos.quantity != j_pos.quantity:
                mismatches.append({
                    "flag_type": FLAG_QUANTITY_MISMATCH,
                    "severity": SEVERITY_HIGH,
                    "exchange": ex,
                    "tradingsymbol": sym,
                    "product": prod or None,
                    "broker_quantity": b_pos.quantity,
                    "journal_quantity": j_pos.quantity,
                    "broker_direction": b_pos.direction,
                    "journal_direction": j_pos.direction,
                    "source_trade_ids": source_ids,
                    "broker_snapshot": _snapshot(b_pos),
                    "journal_snapshot": _snapshot(j_pos),
                })
    return mismatches


def _mismatch_key(m: Dict[str, Any]) -> str:
    return f"{m['flag_type']}|{m['exchange']}|{m['tradingsymbol']}|{m.get('product') or ''}"


def _resolve_stale_flags(current_mismatch_keys: Set[str]) -> int:
    """Mark OPEN flags not in current mismatches as RESOLVED. Returns count resolved."""
    now = _now_utc()
    resolved = 0
    with get_journal_connection() as conn:
        rows = conn.execute(
            "SELECT id, flag_type, exchange, tradingsymbol, product FROM reconciliation_flags WHERE status = ?",
            (STATUS_OPEN,),
        ).fetchall()
        for r in rows:
            key = f"{r['flag_type']}|{r['exchange']}|{r['tradingsymbol']}|{r['product'] or ''}"
            if key not in current_mismatch_keys:
                conn.execute(
                    "UPDATE reconciliation_flags SET status = ?, resolved_at = ?, updated_at = ? WHERE id = ?",
                    (STATUS_RESOLVED, now, now, r["id"]),
                )
                resolved += 1
    return resolved


def _upsert_flag(m: Dict[str, Any], now: str) -> Tuple[bool, int]:
    """
    Create new flag or update existing OPEN flag. Returns (created, flag_id).
    """
    key = _mismatch_key(m)
    prod_val = m.get("product") or ""
    with get_journal_connection() as conn:
        row = conn.execute(
            """
            SELECT id, occurrence_count FROM reconciliation_flags
            WHERE status = ? AND flag_type = ? AND exchange = ? AND tradingsymbol = ?
            AND COALESCE(product, '') = COALESCE(?, '')
            LIMIT 1
            """,
            (STATUS_OPEN, m["flag_type"], m["exchange"], m["tradingsymbol"], prod_val),
        ).fetchone()
        broker_json = json.dumps(m.get("broker_snapshot")) if m.get("broker_snapshot") else None
        journal_json = json.dumps(m.get("journal_snapshot")) if m.get("journal_snapshot") else None
        source_ids_json = json.dumps(m.get("source_trade_ids") or [])
        if row:
            count = int(row["occurrence_count"] or 0) + 1
            conn.execute(
                """
                UPDATE reconciliation_flags SET
                    last_seen_at = ?, occurrence_count = ?,
                    broker_quantity = ?, journal_quantity = ?,
                    broker_direction = ?, journal_direction = ?,
                    source_trade_ids_json = ?, broker_snapshot_json = ?, journal_snapshot_json = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    now,
                    count,
                    m.get("broker_quantity"),
                    m.get("journal_quantity"),
                    m.get("broker_direction"),
                    m.get("journal_direction"),
                    source_ids_json,
                    broker_json,
                    journal_json,
                    now,
                    row["id"],
                ),
            )
            return False, row["id"]
        else:
            conn.execute(
                """
                INSERT INTO reconciliation_flags (
                    flag_type, severity, status, exchange, tradingsymbol, product,
                    broker_quantity, journal_quantity, broker_direction, journal_direction,
                    source_trade_ids_json, first_seen_at, last_seen_at,
                    occurrence_count, broker_snapshot_json, journal_snapshot_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
                """,
                (
                    m["flag_type"],
                    m["severity"],
                    STATUS_OPEN,
                    m["exchange"],
                    m["tradingsymbol"],
                    m.get("product"),
                    m.get("broker_quantity"),
                    m.get("journal_quantity"),
                    m.get("broker_direction"),
                    m.get("journal_direction"),
                    source_ids_json,
                    now,
                    now,
                    broker_json,
                    journal_json,
                    now,
                    now,
                ),
            )
            rid = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
            return True, rid


@dataclass
class ReconSummary:
    total_broker_positions: int
    total_journal_positions: int
    flags_open: int
    flags_resolved_this_run: int
    broker_missing_count: int
    journal_missing_count: int
    quantity_mismatch_count: int
    flags_created: int
    system_health: str  # CLEAN | WARNING | CRITICAL


def run_reconciliation_check(kite: Any, repo: Optional[JournalRepository] = None) -> ReconSummary:
    """
    Full reconciliation check: load both sides, compare, manage flags, auto-resolve.
    Idempotent: repeated runs only update occurrence counts; no duplicate flags.
    """
    repo = repo or JournalRepository()
    broker = load_broker_positions(kite)
    journal, journal_trade_ids = load_journal_positions(repo)
    mismatches = compare_positions(broker, journal, journal_trade_ids)

    broker_missing = sum(1 for m in mismatches if m["flag_type"] == FLAG_BROKER_MISSING)
    journal_missing = sum(1 for m in mismatches if m["flag_type"] == FLAG_JOURNAL_MISSING)
    qty_mismatch = sum(1 for m in mismatches if m["flag_type"] == FLAG_QUANTITY_MISMATCH)

    current_keys = {_mismatch_key(m) for m in mismatches}
    flags_resolved = _resolve_stale_flags(current_keys)

    now = _now_utc()
    flags_created = 0
    for m in mismatches:
        created, _ = _upsert_flag(m, now)
        if created:
            flags_created += 1

    with get_journal_connection() as conn:
        open_count = conn.execute(
            "SELECT COUNT(*) AS n FROM reconciliation_flags WHERE status = ?",
            (STATUS_OPEN,),
        ).fetchone()["n"]

    if open_count == 0:
        system_health = "CLEAN"
    elif any(m["severity"] == SEVERITY_HIGH for m in mismatches):
        system_health = "CRITICAL"
    else:
        system_health = "WARNING"

    logger.info(
        "recon_check: broker=%s journal=%s mismatches=%s flags_created=%s flags_resolved=%s open=%s health=%s",
        len(broker),
        len(journal),
        len(mismatches),
        flags_created,
        flags_resolved,
        open_count,
        system_health,
    )

    return ReconSummary(
        total_broker_positions=len(broker),
        total_journal_positions=len(journal),
        flags_open=open_count,
        flags_resolved_this_run=flags_resolved,
        broker_missing_count=broker_missing,
        journal_missing_count=journal_missing,
        quantity_mismatch_count=qty_mismatch,
        flags_created=flags_created,
        system_health=system_health,
    )


def get_recon_flags_for_open_trades() -> Dict[str, Dict[str, Any]]:
    """
    Return map of position_key -> flag for OPEN flags.
    position_key = exchange|tradingsymbol|product (same as _position_key).
    Use to join flags onto journal open trades for display.
    """
    flags = get_recon_flags(status=STATUS_OPEN)
    out: Dict[str, Dict[str, Any]] = {}
    for f in flags:
        key = _position_key(
            f.get("exchange") or "",
            f.get("tradingsymbol") or "",
            f.get("product") or "",
        )
        out[key] = f
    return out


def get_recon_flags(status: str = STATUS_OPEN) -> List[Dict[str, Any]]:
    """Fetch flags for display. status: OPEN, RESOLVED, ACKNOWLEDGED, IGNORED, or empty for all."""
    with get_journal_connection() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM reconciliation_flags WHERE status = ? ORDER BY last_seen_at DESC",
                (status,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM reconciliation_flags ORDER BY last_seen_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]
