"""
Simple dataclass models for journal entities.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class ExecutionRow:
    """One row in executions table (raw, immutable)."""
    id: Optional[int]
    order_id: str
    exchange_timestamp: str
    tradingsymbol: str
    exchange: str
    instrument_type: Optional[str]
    transaction_type: str
    quantity: int
    price: float
    product: str
    segment: str
    source: str
    created_at: str
    ingestion_batch_id: Optional[int] = None


@dataclass
class TradeRow:
    """One row in trades table (grouped logical trade). status: OPEN | PENDING_EXPIRED | CLOSED."""
    id: Optional[int]
    tradingsymbol: str
    exchange: str
    product: str
    direction: str  # LONG / SHORT
    entry_time: str
    exit_time: Optional[str]
    status: str  # OPEN | PENDING_EXPIRED | CLOSED
    net_quantity: int
    total_entry_qty: int
    total_exit_qty: int
    avg_entry_price: float
    avg_exit_price: float
    realized_pnl: Optional[float]
    created_at: str
    updated_at: str
    # Expiry reconciliation (nullable)
    computed_expiry_date: Optional[str] = None
    expiry_parse_type: Optional[str] = None
    closed_reason: Optional[str] = None  # EXIT_ORDER | EXPIRED | MANUAL
    closed_at: Optional[str] = None
    expiry_date: Optional[str] = None
    instrument_type: Optional[str] = None
    segment: Optional[str] = None
    lot_size: Optional[int] = None
    close_source: Optional[str] = None
    closed_by_system: Optional[bool] = None
    is_expiry_closed: Optional[bool] = None
    recon_status: Optional[str] = None
    recon_notes: Optional[str] = None
    stable_trade_id: Optional[str] = None  # deterministic builder id; durable linkage


@dataclass
class TradePlanRow:
    """One row in trade_plans table (Phase 4: lots, qty_per_lot, strategy_label, computed risk/reward)."""
    id: Optional[int]
    trade_id: Optional[int]
    planned_date: str
    symbol_family: Optional[str]
    exchange: Optional[str]
    tradingsymbol: str
    direction: str
    planned_entry: float
    planned_sl: float
    planned_target: float
    planned_qty: int
    planned_lots: int
    qty_per_lot: int
    planned_rr: Optional[float]
    planned_risk_rupees: Optional[float]
    max_reward_rupees: Optional[float]
    max_risk_rupees: Optional[float]
    strategy: str
    strategy_label: str
    notes: str
    mistakes: str
    screenshot_path: Optional[str]
    screenshot_added_at: Optional[str]
    created_at: str
    updated_at: str
    stable_trade_id: Optional[str] = None
