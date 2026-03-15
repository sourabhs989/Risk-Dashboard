"""
Hedge position detection and classification.

Conservative heuristics-based hedge detection using only available position/order data.
No OTM/spot-based logic (no live quotes).
"""
from __future__ import annotations

import logging
from typing import Dict, List, Literal, Optional, Tuple

logger = logging.getLogger(__name__)

# Index underlying prefixes (extendable list)
INDEX_PREFIXES = [
    "NIFTY",
    "BANKNIFTY",
    "FINNIFTY",
    "SENSEX",
    "MIDCPNIFTY",
]


def _is_option_symbol(exchange: str, tradingsymbol: str) -> bool:
    """Check if position is an option (NFO exchange with CE/PE in symbol)."""
    if exchange.upper() != "NFO":
        return False
    symbol_upper = tradingsymbol.upper()
    return "CE" in symbol_upper or "PE" in symbol_upper


def _is_index_underlying(tradingsymbol: str) -> bool:
    """Check if tradingsymbol belongs to an index underlying."""
    symbol_upper = tradingsymbol.upper()
    for prefix in INDEX_PREFIXES:
        if symbol_upper.startswith(prefix):
            return True
    return False


def _extract_underlying_family(tradingsymbol: str) -> str:
    """
    Extract underlying family from tradingsymbol.
    For index options/futures: returns prefix (e.g., "NIFTY", "BANKNIFTY")
    For stocks: returns starting alpha portion (simple fallback).
    """
    symbol_upper = tradingsymbol.upper()
    
    # Check for index prefixes
    for prefix in INDEX_PREFIXES:
        if symbol_upper.startswith(prefix):
            return prefix
    
    # For stocks, extract leading alphabetic characters
    # Simple approach: take first part before any numbers
    family = ""
    for char in tradingsymbol:
        if char.isalpha():
            family += char
        else:
            break
    
    return family if family else tradingsymbol


def _has_opposite_direction_exposure(
    position: Dict,
    all_positions: List[Dict],
) -> bool:
    """
    Check if there exists any opposite-direction exposure in the same underlying family.
    This is a weak signal and optional - does not block hedge classification.
    """
    position_family = _extract_underlying_family(position.get("tradingsymbol", ""))
    position_direction = "LONG" if float(position.get("quantity", 0)) > 0 else "SHORT"
    
    if not position_family:
        return False
    
    # Look for opposite direction positions in same family
    for other_pos in all_positions:
        if other_pos == position:
            continue
        
        other_family = _extract_underlying_family(other_pos.get("tradingsymbol", ""))
        other_direction = "LONG" if float(other_pos.get("quantity", 0)) > 0 else "SHORT"
        
        # Same family, opposite direction
        if other_family == position_family and other_direction != position_direction:
            # Check if it's a directional position (futures or short options)
            other_exchange = other_pos.get("exchange", "").upper()
            other_symbol = other_pos.get("tradingsymbol", "").upper()
            
            # Futures are always directional
            if other_exchange == "NFO" and ("FUT" in other_symbol or "FUTURE" in other_symbol):
                return True
            
            # Short options are directional
            if other_direction == "SHORT" and _is_option_symbol(other_exchange, other_symbol):
                return True
    
    return False


def compute_hedge_score(
    position: Dict,
    has_sl_protection: bool,
    cheap_premium_threshold: float = 60.0,
) -> Tuple[int, Dict[str, int]]:
    """
    Compute hedge score for a position.
    
    Args:
        position: Position dict with exchange, tradingsymbol, quantity, average_price, product
        has_sl_protection: True if position has matched SL/GTT protection
        cheap_premium_threshold: Threshold for "cheap premium" (default 60)
    
    Returns:
        Tuple of (total_score, signal_breakdown)
    """
    exchange = position.get("exchange", "").strip().upper()
    tradingsymbol = position.get("tradingsymbol", "").strip()
    quantity = float(position.get("quantity", 0))
    average_price = float(position.get("average_price") or position.get("price") or 0.0)
    
    signals = {}
    score = 0
    
    # Signal 1: Is BUY position? (qty > 0) => +40
    is_buy = quantity > 0
    if is_buy:
        signals["is_buy"] = 40
        score += 40
    
    # Signal 2: Is option symbol? => +30
    is_option = _is_option_symbol(exchange, tradingsymbol)
    if is_option:
        signals["is_option"] = 30
        score += 30
    
    # Signal 3: Cheap premium? => +30
    if average_price > 0 and average_price <= cheap_premium_threshold:
        signals["cheap_premium"] = 30
        score += 30
    
    # Signal 4: Index underlying? => +15
    if _is_index_underlying(tradingsymbol):
        signals["index_underlying"] = 15
        score += 15
    
    # Signal 5: Has SL protection? => -100 (strong negative)
    if has_sl_protection:
        signals["has_sl_protection"] = -100
        score -= 100
    
    return score, signals


def classify_hedge(
    position: Dict,
    has_sl_protection: bool,
    all_positions: List[Dict],
    cheap_premium_threshold: float = 60.0,
    override: Optional[bool] = None,
) -> Tuple[bool, Literal["ACTIVE", "RESERVE", "CANDIDATE", "NONE"], int, Dict[str, int]]:
    """
    Classify position as hedge and determine mode.
    
    Args:
        position: Position dict
        has_sl_protection: True if position has matched SL/GTT protection
        all_positions: All open positions (for exposure detection)
        cheap_premium_threshold: Threshold for cheap premium
        override: User override (True/False) or None
    
    Returns:
        Tuple of (is_hedge, hedge_mode, score, signal_breakdown)
    """
    # If user override exists, use it (highest priority)
    if override is not None:
        score, signals = compute_hedge_score(position, has_sl_protection, cheap_premium_threshold)
        
        if override:
            # User says it's a hedge - determine mode
            has_exposure = _has_opposite_direction_exposure(position, all_positions)
            mode = "ACTIVE" if has_exposure else "RESERVE"
            return True, mode, score, signals
        else:
            # User says it's NOT a hedge
            return False, "NONE", score, signals
    
    # Auto-classification
    score, signals = compute_hedge_score(position, has_sl_protection, cheap_premium_threshold)
    
    if score >= 90:
        # High confidence hedge
        has_exposure = _has_opposite_direction_exposure(position, all_positions)
        mode = "ACTIVE" if has_exposure else "RESERVE"
        return True, mode, score, signals
    elif score >= 70:
        # Candidate (not auto-tagged, but user can override)
        return False, "CANDIDATE", score, signals
    else:
        # Not a hedge
        return False, "NONE", score, signals
