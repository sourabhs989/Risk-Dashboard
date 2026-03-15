"""
Open Exposure (Open Risk) calculation module.

Calculates total open risk across positions based on stop-loss orders.
Redesigned for rock-solid correctness and testability.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional, Tuple

from risk_dashboard.risk.hedge_detection import classify_hedge
from risk_dashboard.storage.deleted_positions import (
    build_position_key_from_raw,
    get_deleted_position_keys,
    is_position_key_deleted,
)
from risk_dashboard.storage.hedge_overrides import get_all_overrides
from risk_dashboard.storage.store import get_config

logger = logging.getLogger(__name__)


# ============================================================================
# DATA STRUCTURES
# ============================================================================

@dataclass(frozen=True)
class ProtectiveExit:
    """Normalized protective exit order (from regular SL or GTT)."""
    source: Literal["regular_sl", "gtt"]
    exchange: str
    tradingsymbol: str
    transaction_type: str  # BUY or SELL
    trigger_price: float
    quantity: int
    status: str
    timestamp: Optional[str] = None
    raw_reference: Optional[str] = None  # order_id or gtt_id for debugging


@dataclass(frozen=True)
class ProtectedPosition:
    """Position with matched protective exit."""
    exchange: str
    tradingsymbol: str
    quantity: int
    direction: Literal["LONG", "SHORT"]
    entry_price: float
    stop_trigger: float
    covered_qty: int
    unprotected_qty: int
    per_unit_risk: float
    risk_rupees: float
    risk_pct_of_capital: float  # % of risk capital (computed in business logic)
    source_used: Literal["regular_sl", "gtt"]
    flags: List[str] = field(default_factory=list)
    is_hedge: bool = False  # Hedge position flag
    hedge_mode: Literal["ACTIVE", "RESERVE", "CANDIDATE", "NONE"] = "NONE"  # Hedge classification
    product: Optional[str] = None  # Product field for instrument key matching


@dataclass(frozen=True)
class UnprotectedPosition:
    """Position without adequate protective exit."""
    exchange: str
    tradingsymbol: str
    quantity: int
    direction: Literal["LONG", "SHORT"]
    entry_price: Optional[float]
    reason: str
    candidate_exits: List[ProtectiveExit] = field(default_factory=list)
    flags: List[str] = field(default_factory=list)
    is_hedge: bool = False  # Hedge position flag
    hedge_mode: Literal["ACTIVE", "RESERVE", "CANDIDATE", "NONE"] = "NONE"  # Hedge classification
    product: Optional[str] = None  # Product field for instrument key matching


@dataclass(frozen=True)
class OpenExposureResult:
    """Total open exposure calculation result."""
    total_risk_rupees: float
    total_exposure_pct: float  # % of risk capital (computed in business logic)
    risk_capital: float
    exposure_status: Literal["GREEN", "YELLOW", "RED", "DARK_RED"]  # Computed in business logic
    protected_positions: List[ProtectedPosition]
    unprotected_positions: List[UnprotectedPosition]
    unprotected_positions_count: int
    total_unprotected_qty: int
    as_of_utc: str
    errors: List[str] = field(default_factory=list)
    data_health_flags: List[str] = field(default_factory=list)  # e.g., ["api_failed", "stale_data"]


# ============================================================================
# PART A: DATA LAYER (FETCH)
# ============================================================================

def fetch_open_positions(positions: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Fetch and filter open positions from Kite API response.
    
    Args:
        positions: Raw positions dict from kite.positions() with 'net' key
        
    Returns:
        List of open position dicts (quantity != 0)
    """
    if not isinstance(positions, dict):
        logger.warning("fetch_open_positions: positions is not a dict")
        return []
    
    net_positions = positions.get("net", [])
    if not isinstance(net_positions, list):
        logger.warning("fetch_open_positions: net positions is not a list")
        return []
    
    open_positions = []
    for pos in net_positions:
        if not isinstance(pos, dict):
            continue
        
        qty = pos.get("quantity", 0)
        try:
            qty_float = float(qty)
            if abs(qty_float) > 0:
                open_positions.append(pos)
        except (ValueError, TypeError):
            continue
    
    logger.debug(f"fetch_open_positions: found {len(open_positions)} open positions")
    for pos in open_positions:
        symbol = pos.get("tradingsymbol", "UNKNOWN")
        exchange = pos.get("exchange", "UNKNOWN")
        qty = pos.get("quantity", 0)
        logger.debug(f"  - {exchange}:{symbol}, qty={qty}")
    
    return open_positions


def fetch_active_sl_orders(orders: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Fetch and filter active stop-loss orders from regular orderbook.
    
    Args:
        orders: List of orders from kite.orders()
        
    Returns:
        List of active SL/SL-M orders
    """
    if not isinstance(orders, list):
        logger.warning("fetch_active_sl_orders: orders is not a list")
        return []
    
    active_sl_orders = []
    excluded_statuses = {
        "COMPLETE", "CANCELLED", "REJECTED", "CANCELED", 
        "FILLED", "EXPIRED", "CANCELLED BY USER"
    }
    
    for order in orders:
        if not isinstance(order, dict):
            continue
        
        # Check order type
        order_type = order.get("order_type", "").strip().upper()
        if order_type not in {"SL", "SL-M"}:
            continue
        
        # Check status (only active/pending)
        status = order.get("status", "").strip().upper()
        if status in excluded_statuses:
            continue
        
        # Must have trigger_price
        trigger_price = order.get("trigger_price")
        if trigger_price is None:
            logger.debug(f"fetch_active_sl_orders: skipping order {order.get('order_id')} - no trigger_price")
            continue
        
        try:
            float(trigger_price)  # Validate numeric
        except (ValueError, TypeError):
            logger.debug(f"fetch_active_sl_orders: skipping order {order.get('order_id')} - invalid trigger_price")
            continue
        
        active_sl_orders.append(order)
    
    logger.debug(f"fetch_active_sl_orders: found {len(active_sl_orders)} active SL orders")
    for order in active_sl_orders:
        symbol = order.get("tradingsymbol", "UNKNOWN")
        exchange = order.get("exchange", "UNKNOWN")
        txn_type = order.get("transaction_type", "UNKNOWN")
        trigger = order.get("trigger_price")
        qty = order.get("quantity", 0)
        status = order.get("status", "UNKNOWN")
        logger.debug(f"  - {exchange}:{symbol}, {txn_type}, trigger={trigger}, qty={qty}, status={status}")
    
    return active_sl_orders


def fetch_active_gtt_orders(gtt_orders: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Fetch and filter active GTT orders.
    
    Args:
        gtt_orders: List of GTT orders from kite.get_gtts()
        
    Returns:
        List of active GTT orders
    """
    if not isinstance(gtt_orders, list):
        logger.warning("fetch_active_gtt_orders: gtt_orders is not a list")
        return []
    
    active_gtts = []
    for gtt in gtt_orders:
        if not isinstance(gtt, dict):
            continue
        
        status = gtt.get("status", "").strip().lower()
        if status != "active":
            continue
        
        active_gtts.append(gtt)
    
    logger.debug(f"fetch_active_gtt_orders: found {len(active_gtts)} active GTT orders")
    return active_gtts


# ============================================================================
# PART B: NORMALIZE & COMBINE PROTECTION ORDERS
# ============================================================================

def normalize_regular_sl_order(order: Dict[str, Any]) -> Optional[ProtectiveExit]:
    """Normalize a regular SL order to ProtectiveExit."""
    try:
        exchange = order.get("exchange", "").strip()
        tradingsymbol = order.get("tradingsymbol", "").strip()
        transaction_type = order.get("transaction_type", "").strip().upper()
        trigger_price = float(order.get("trigger_price"))
        quantity = int(abs(float(order.get("quantity", 0))))
        status = order.get("status", "").strip()
        order_id = str(order.get("order_id", ""))
        timestamp = order.get("order_timestamp") or order.get("exchange_update_timestamp")
        
        if not exchange or not tradingsymbol or not transaction_type:
            logger.debug(f"normalize_regular_sl_order: missing required fields for order {order_id}")
            return None
        
        if trigger_price <= 0 or quantity <= 0:
            logger.debug(f"normalize_regular_sl_order: invalid trigger_price or quantity for order {order_id}")
            return None
        
        return ProtectiveExit(
            source="regular_sl",
            exchange=exchange,
            tradingsymbol=tradingsymbol,
            transaction_type=transaction_type,
            trigger_price=trigger_price,
            quantity=quantity,
            status=status,
            timestamp=timestamp,
            raw_reference=order_id,
        )
    except (ValueError, TypeError, KeyError) as e:
        logger.debug(f"normalize_regular_sl_order: error normalizing order: {e}")
        return None


def normalize_gtt_order(gtt: Dict[str, Any]) -> List[ProtectiveExit]:
    """
    Normalize a GTT order to one or more ProtectiveExit objects.
    
    Returns list because a GTT can have multiple legs (OCO).
    """
    exits = []
    
    try:
        gtt_id = str(gtt.get("id", ""))
        condition = gtt.get("condition", {})
        if not isinstance(condition, dict):
            logger.debug(f"normalize_gtt_order: GTT {gtt_id} has no condition dict")
            return []
        
        exchange = condition.get("exchange", "").strip()
        tradingsymbol = condition.get("tradingsymbol", "").strip()
        trigger_values = condition.get("trigger_values", [])
        
        if not exchange or not tradingsymbol:
            logger.debug(f"normalize_gtt_order: GTT {gtt_id} missing exchange/tradingsymbol")
            return []
        
        if not isinstance(trigger_values, list) or len(trigger_values) == 0:
            logger.debug(f"normalize_gtt_order: GTT {gtt_id} has no trigger_values")
            return []
        
        # Get orders (legs) that will be placed when GTT triggers
        gtt_orders_list = gtt.get("orders", [])
        if not isinstance(gtt_orders_list, list) or len(gtt_orders_list) == 0:
            logger.debug(f"normalize_gtt_order: GTT {gtt_id} has no orders")
            return []
        
        # Infer GTT type from trigger_values length
        is_two_leg = len(trigger_values) == 2
        
        # For each order leg, create a protective exit
        for gtt_order in gtt_orders_list:
            if not isinstance(gtt_order, dict):
                continue
            
            # Check if this leg matches the instrument
            leg_symbol = gtt_order.get("tradingsymbol", "").strip()
            leg_exchange = gtt_order.get("exchange", "").strip()
            
            if leg_symbol != tradingsymbol or leg_exchange != exchange:
                continue  # This leg is for a different instrument
            
            transaction_type = gtt_order.get("transaction_type", "").strip().upper()
            quantity = int(abs(float(gtt_order.get("quantity", 0))))
            
            if not transaction_type or quantity <= 0:
                continue
            
            # Determine trigger price
            # For single-leg: use trigger_values[0]
            # For two-leg (OCO): need to determine which trigger is the SL side
            if not is_two_leg:
                trigger_price = float(trigger_values[0])
            else:
                # Two-leg OCO: determine SL trigger
                # For LONG: SL is lower trigger (SELL below entry)
                # For SHORT: SL is higher trigger (BUY above entry)
                # If transaction_type is SELL, it's likely a LONG position's SL (lower trigger)
                # If transaction_type is BUY, it's likely a SHORT position's SL (higher trigger)
                trigger_0 = float(trigger_values[0])
                trigger_1 = float(trigger_values[1])
                
                if transaction_type == "SELL":
                    # LONG position SL: choose lower trigger
                    trigger_price = min(trigger_0, trigger_1)
                else:  # BUY
                    # SHORT position SL: choose higher trigger
                    trigger_price = max(trigger_0, trigger_1)
            
            if trigger_price <= 0:
                logger.debug(f"normalize_gtt_order: GTT {gtt_id} has invalid trigger_price")
                continue
            
            exit_obj = ProtectiveExit(
                source="gtt",
                exchange=exchange,
                tradingsymbol=tradingsymbol,
                transaction_type=transaction_type,
                trigger_price=trigger_price,
                quantity=quantity,
                status="active",
                timestamp=gtt.get("created_at") or gtt.get("updated_at"),
                raw_reference=gtt_id,
            )
            exits.append(exit_obj)
        
        logger.debug(f"normalize_gtt_order: GTT {gtt_id} normalized to {len(exits)} protective exit(s)")
        return exits
        
    except (ValueError, TypeError, KeyError) as e:
        logger.debug(f"normalize_gtt_order: error normalizing GTT: {e}")
        return []


def build_protection_map(
    regular_sl_orders: List[Dict[str, Any]],
    gtt_orders: List[Dict[str, Any]],
) -> Dict[Tuple[str, str], List[ProtectiveExit]]:
    """
    Build a protection map keyed by (exchange, tradingsymbol).
    
    Returns:
        Dict mapping (exchange, symbol) -> list of ProtectiveExit objects
    """
    protection_map: Dict[Tuple[str, str], List[ProtectiveExit]] = {}
    
    # Normalize regular SL orders
    for order in regular_sl_orders:
        exit_obj = normalize_regular_sl_order(order)
        if exit_obj:
            key = (exit_obj.exchange, exit_obj.tradingsymbol)
            if key not in protection_map:
                protection_map[key] = []
            protection_map[key].append(exit_obj)
    
    # Normalize GTT orders
    for gtt in gtt_orders:
        exits = normalize_gtt_order(gtt)
        for exit_obj in exits:
            key = (exit_obj.exchange, exit_obj.tradingsymbol)
            if key not in protection_map:
                protection_map[key] = []
            protection_map[key].append(exit_obj)
    
    # Log protection map
    logger.debug(f"build_protection_map: built map with {len(protection_map)} instruments")
    for (exchange, symbol), exits in protection_map.items():
        logger.debug(f"  - {exchange}:{symbol}: {len(exits)} exit(s) (sources: {[e.source for e in exits]})")
    
    return protection_map


# ============================================================================
# PART C: MATCH POSITIONS TO PROTECTION + COMPUTE RISK
# ============================================================================

def match_position_to_protection(
    position: Dict[str, Any],
    protection_map: Dict[Tuple[str, str], List[ProtectiveExit]],
) -> Tuple[Optional[ProtectedPosition], Optional[UnprotectedPosition]]:
    """
    Match a position to protective exits and compute risk.
    
    Returns:
        Tuple of (ProtectedPosition or None, UnprotectedPosition or None)
        One will be None, the other will have the result.
    """
    # Extract product for instrument key matching
    product = position.get("product", "").strip() or None
    exchange = position.get("exchange", "").strip()
    tradingsymbol = position.get("tradingsymbol", "").strip()
    qty = position.get("quantity", 0)
    
    try:
        qty_float = float(qty)
        qty_int = int(abs(qty_float))
    except (ValueError, TypeError):
        logger.debug(f"match_position_to_protection: invalid quantity for {exchange}:{tradingsymbol}")
        return None, UnprotectedPosition(
            exchange=exchange,
            tradingsymbol=tradingsymbol,
            quantity=0,
            direction="LONG",
            entry_price=None,
            reason="invalid_quantity",
            flags=["invalid_quantity"],
            is_hedge=False,
            hedge_mode="NONE",
            product=product,
        )
    
    direction = "LONG" if qty_float > 0 else "SHORT"
    required_transaction = "SELL" if direction == "LONG" else "BUY"
    
    # Get entry price
    entry_price = position.get("average_price") or position.get("price") or 0.0
    try:
        entry_price_float = float(entry_price)
    except (ValueError, TypeError):
        entry_price_float = 0.0
    
    # Get candidate protective exits
    key = (exchange, tradingsymbol)
    candidate_exits = protection_map.get(key, [])
    
    # Filter by required transaction type
    matching_exits = [e for e in candidate_exits if e.transaction_type == required_transaction]
    
    logger.debug(f"match_position_to_protection: {exchange}:{tradingsymbol} ({direction}, qty={qty_int})")
    logger.debug(f"  - Found {len(candidate_exits)} total exits, {len(matching_exits)} matching transaction type")
    
    if len(matching_exits) == 0:
        return None, UnprotectedPosition(
            exchange=exchange,
            tradingsymbol=tradingsymbol,
            quantity=qty_int,
            direction=direction,
            entry_price=entry_price_float if entry_price_float > 0 else None,
            reason="no_stop_found",
            candidate_exits=candidate_exits,
            flags=[],
            is_hedge=False,  # Will be set later in compute_total_open_exposure
            hedge_mode="NONE",
            product=product,
        )
    
    # Select best exit(s) and compute covered quantity
    # Strategy: prefer latest exit, sum quantities if multiple exits exist
    # Sort by timestamp (most recent first), then by quantity (largest first)
    matching_exits.sort(
        key=lambda e: (
            e.timestamp or "",
            -e.quantity  # Negative for descending
        ),
        reverse=True
    )
    
    # Calculate covered quantity (cap at position quantity)
    total_covered_qty = sum(e.quantity for e in matching_exits)
    covered_qty = min(qty_int, total_covered_qty)
    unprotected_qty = qty_int - covered_qty
    
    # Use the first (best) exit's trigger price
    selected_exit = matching_exits[0]
    stop_trigger = selected_exit.trigger_price
    
    logger.debug(f"  - Selected exit: {selected_exit.source}, trigger={stop_trigger}, qty={selected_exit.quantity}")
    logger.debug(f"  - Covered: {covered_qty}, Unprotected: {unprotected_qty}")
    
    # Compute risk
    if entry_price_float <= 0:
        return None, UnprotectedPosition(
            exchange=exchange,
            tradingsymbol=tradingsymbol,
            quantity=qty_int,
            direction=direction,
            entry_price=None,
            reason="missing_entry_price",
            candidate_exits=matching_exits,
            flags=["missing_entry_price"],
            is_hedge=False,  # Will be set later in compute_total_open_exposure
            hedge_mode="NONE",
            product=product,
        )
    
    # Calculate per-unit risk
    if direction == "LONG":
        per_unit_risk = entry_price_float - stop_trigger
        # For LONG: stop should be BELOW entry (stop < entry), so per_unit_risk should be positive
        # If negative, stop is above entry (wrong direction)
    else:  # SHORT
        per_unit_risk = stop_trigger - entry_price_float
        # For SHORT: stop should be ABOVE entry (stop > entry), so per_unit_risk should be positive
        # If negative, stop is below entry (wrong direction)
    
    # Check for zero or negative risk (trailing SL)
    flags = []
    if per_unit_risk <= 0:
        # Zero or negative risk means stop is at or beyond entry (trailing SL in profit)
        flags.append("risk_zero_trailing")
    
    # Clamp to 0 for numeric reporting, but keep flags
    per_unit_risk_clamped = max(0.0, per_unit_risk)
    risk_rupees = per_unit_risk_clamped * covered_qty
    
    logger.debug(f"  - Entry: {entry_price_float}, Stop: {stop_trigger}, Per-unit risk: {per_unit_risk}")
    logger.debug(f"  - Risk ₹: {risk_rupees}, Flags: {flags}")
    
    return ProtectedPosition(
        exchange=exchange,
        tradingsymbol=tradingsymbol,
        quantity=qty_int,
        direction=direction,
        entry_price=entry_price_float,
        stop_trigger=stop_trigger,
        covered_qty=covered_qty,
        unprotected_qty=unprotected_qty,
        per_unit_risk=per_unit_risk_clamped,
        risk_rupees=risk_rupees,
        risk_pct_of_capital=0.0,  # Will be computed later in compute_total_open_exposure
        source_used=selected_exit.source,
        flags=flags,
        is_hedge=False,  # Will be set later in compute_total_open_exposure
        hedge_mode="NONE",
        product=product,
    ), None


def compute_total_open_exposure(
    positions: Dict[str, Any],
    orders: List[Dict[str, Any]],
    risk_capital: float,
    gtt_orders: Optional[List[Dict[str, Any]]] = None,
) -> OpenExposureResult:
    """
    Compute total open exposure across all positions.
    
    This is the main entry point for the calculation.
    """
    errors = []
    
    if risk_capital <= 0:
        errors.append("Risk capital must be greater than 0")
        return OpenExposureResult(
            total_risk_rupees=0.0,
            total_exposure_pct=0.0,
            risk_capital=risk_capital,
            protected_positions=[],
            unprotected_positions=[],
            unprotected_positions_count=0,
            total_unprotected_qty=0,
            as_of_utc=datetime.now(timezone.utc).isoformat(),
            errors=errors,
        )
    
    # PART A: Fetch data
    logger.debug("=" * 60)
    logger.debug("compute_total_open_exposure: Starting calculation")
    
    open_positions = fetch_open_positions(positions)
    # Exclude positions the user has deleted (product-agnostic match so Journal and Control Center stay in sync)
    deleted_keys = get_deleted_position_keys()
    if deleted_keys:
        open_positions = [
            p for p in open_positions
            if not is_position_key_deleted(build_position_key_from_raw(p), deleted_keys)
        ]
        logger.debug(f"compute_total_open_exposure: filtered to {len(open_positions)} positions after excluding {len(deleted_keys)} deleted")
    active_sl_orders = fetch_active_sl_orders(orders)
    
    if gtt_orders is None:
        gtt_orders = []
    active_gtts = fetch_active_gtt_orders(gtt_orders)
    
    # PART B: Build protection map
    protection_map = build_protection_map(active_sl_orders, active_gtts)
    
    # Load hedge overrides and cheap premium threshold
    hedge_overrides = get_all_overrides()
    cheap_premium_threshold = get_config("hedge", "cheap_premium_threshold", 60.0)
    
    # Helper function to build instrument key for override lookup
    def _get_instrument_key(pos: Dict) -> str:
        exchange = pos.get("exchange", "").strip()
        tradingsymbol = pos.get("tradingsymbol", "").strip()
        product = pos.get("product", "").strip()
        if product:
            return f"{exchange}:{tradingsymbol}:{product}"
        return f"{exchange}:{tradingsymbol}"
    
    # PART C: Match positions and compute risk
    protected_positions = []
    unprotected_positions = []
    total_risk_rupees = 0.0
    total_unprotected_qty = 0
    
    for position in open_positions:
        try:
            protected, unprotected = match_position_to_protection(
                position, 
                protection_map
            )
            
            # Determine hedge classification
            has_sl_protection = protected is not None
            instrument_key = _get_instrument_key(position)
            override = hedge_overrides.get(instrument_key)
            
            is_hedge, hedge_mode, hedge_score, hedge_signals = classify_hedge(
                position=position,
                has_sl_protection=has_sl_protection,
                all_positions=open_positions,
                cheap_premium_threshold=cheap_premium_threshold,
                override=override,
            )
            
            if protected:
                # Update protected position with hedge fields
                protected_with_hedge = ProtectedPosition(
                    exchange=protected.exchange,
                    tradingsymbol=protected.tradingsymbol,
                    quantity=protected.quantity,
                    direction=protected.direction,
                    entry_price=protected.entry_price,
                    stop_trigger=protected.stop_trigger,
                    covered_qty=protected.covered_qty,
                    unprotected_qty=protected.unprotected_qty,
                    per_unit_risk=protected.per_unit_risk,
                    risk_rupees=protected.risk_rupees,
                    risk_pct_of_capital=protected.risk_pct_of_capital,
                    source_used=protected.source_used,
                    flags=protected.flags,
                    is_hedge=is_hedge,
                    hedge_mode=hedge_mode,
                    product=protected.product,
                )
                protected_positions.append(protected_with_hedge)
                total_risk_rupees += protected.risk_rupees
                if protected.unprotected_qty > 0 and not is_hedge:
                    total_unprotected_qty += protected.unprotected_qty
            
            if unprotected:
                unprotected_with_hedge = UnprotectedPosition(
                    exchange=unprotected.exchange,
                    tradingsymbol=unprotected.tradingsymbol,
                    quantity=unprotected.quantity,
                    direction=unprotected.direction,
                    entry_price=unprotected.entry_price,
                    reason=unprotected.reason,
                    candidate_exits=unprotected.candidate_exits,
                    flags=unprotected.flags,
                    is_hedge=is_hedge,
                    hedge_mode=hedge_mode,
                    product=unprotected.product,
                )
                unprotected_positions.append(unprotected_with_hedge)
                if not is_hedge:
                    total_unprotected_qty += unprotected.quantity
        
        except Exception as e:
            error_msg = f"Error processing position {position.get('tradingsymbol', 'UNKNOWN')}: {str(e)}"
            logger.exception(error_msg)
            errors.append(error_msg)
            continue
    
    # Calculate exposure percentage
    total_exposure_pct = (total_risk_rupees / risk_capital * 100) if risk_capital > 0 else 0.0
    
    # Compute exposure status (business logic determines thresholds)
    if total_exposure_pct < 2.5:
        exposure_status = "GREEN"
    elif total_exposure_pct < 4.5:
        exposure_status = "YELLOW"
    elif total_exposure_pct < 5.0:
        exposure_status = "RED"
    else:
        exposure_status = "DARK_RED"
    
    # Compute risk_pct_of_capital for each protected position (preserve hedge fields)
    protected_with_pct = []
    for pos in protected_positions:
        risk_pct = (pos.risk_rupees / risk_capital * 100) if risk_capital > 0 else 0.0
        protected_with_pct.append(
            ProtectedPosition(
                exchange=pos.exchange,
                tradingsymbol=pos.tradingsymbol,
                quantity=pos.quantity,
                direction=pos.direction,
                entry_price=pos.entry_price,
                stop_trigger=pos.stop_trigger,
                covered_qty=pos.covered_qty,
                unprotected_qty=pos.unprotected_qty,
                per_unit_risk=pos.per_unit_risk,
                risk_rupees=pos.risk_rupees,
                risk_pct_of_capital=risk_pct,
                source_used=pos.source_used,
                flags=pos.flags,
                is_hedge=pos.is_hedge,
                hedge_mode=pos.hedge_mode,
                product=pos.product,
            )
        )
    
    # Count unprotected positions (excluding hedges)
    unprotected_positions_count = sum(
        1 for pos in unprotected_positions if not pos.is_hedge
    )
    
    logger.debug("=" * 60)
    logger.debug(f"compute_total_open_exposure: Results")
    logger.debug(f"  - Total risk ₹: {total_risk_rupees:,.2f}")
    logger.debug(f"  - Exposure %: {total_exposure_pct:.2f}%")
    logger.debug(f"  - Exposure status: {exposure_status}")
    logger.debug(f"  - Protected positions: {len(protected_with_pct)}")
    logger.debug(f"  - Unprotected positions: {len(unprotected_positions)}")
    logger.debug(f"  - Total unprotected qty: {total_unprotected_qty}")
    
    return OpenExposureResult(
        total_risk_rupees=total_risk_rupees,
        total_exposure_pct=total_exposure_pct,
        risk_capital=risk_capital,
        exposure_status=exposure_status,
        protected_positions=protected_with_pct,
        unprotected_positions=unprotected_positions,
        unprotected_positions_count=unprotected_positions_count,
        total_unprotected_qty=total_unprotected_qty,
        as_of_utc=datetime.now(timezone.utc).isoformat(),
        errors=errors,
        data_health_flags=[],
    )
