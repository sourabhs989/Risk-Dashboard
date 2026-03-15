from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from kiteconnect import KiteConnect

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class KiteSnapshot:
    """
    A single point-in-time snapshot of account + portfolio state.
    """
    as_of_utc: str
    margins: Dict[str, Any]
    positions: Dict[str, Any]
    holdings: Optional[list]
    orders: Optional[list]


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _to_df(rows: Any) -> pd.DataFrame:
    """Convert various data types to pandas DataFrame."""
    if rows is None:
        return pd.DataFrame()
    if isinstance(rows, pd.DataFrame):
        return rows
    if isinstance(rows, list):
        return pd.DataFrame(rows)
    if isinstance(rows, dict):
        # Sometimes the SDK returns dicts with nested lists; caller can handle raw dict.
        return pd.DataFrame([rows])
    return pd.DataFrame()


def fetch_margins(kite: KiteConnect, segment: str = "equity") -> dict:
    """
    Fetch margins data from Kite API.
    
    For NSE F&O, margins are generally available under segment='equity'.
    Keep it configurable.
    
    Args:
        kite: Authenticated KiteConnect instance
        segment: Market segment ('equity', 'commodity', etc.)
        
    Returns:
        Raw margins dict from Kite API
    """
    return kite.margins(segment)


def get_positions(kite: KiteConnect) -> Dict[str, Any]:
    """
    Fetch positions data from Kite API.
    
    Returns:
        Raw dict from Kite, typically includes 'net' and 'day' lists.
    """
    return kite.positions()


def get_holdings(kite: KiteConnect) -> list:
    """
    Fetch holdings data from Kite API.
    
    Returns:
        List of holdings.
    """
    return kite.holdings()


def get_orders(kite: KiteConnect) -> list:
    """
    Fetch orders data from Kite API.
    
    Returns:
        List of orders.
    """
    return kite.orders()


def get_current_prices(kite: KiteConnect, instruments: List[str]) -> Dict[str, float]:
    """
    Fetch current last traded price (LTP) for multiple instruments.
    
    Args:
        kite: Authenticated KiteConnect instance
        instruments: List of instrument keys in format "EXCHANGE:TRADINGSYMBOL"
                    e.g., ["NFO:NIFTY25JANFUT", "NSE:RELIANCE"]
    
    Returns:
        Dict mapping instrument key to last_price (float)
        Example: {"NFO:NIFTY25JANFUT": 12345.0, "NSE:RELIANCE": 2500.0}
        Missing instruments will not be in the dict.
    """
    if not instruments:
        return {}
    
    try:
        # kite.ltp() takes list of "EXCHANGE:TRADINGSYMBOL" strings
        quote_data = kite.ltp(instruments)
        
        # Extract last_price from each instrument's quote
        prices = {}
        for instrument_key, quote in quote_data.items():
            if isinstance(quote, dict):
                last_price = quote.get("last_price")
                if last_price is not None:
                    try:
                        prices[instrument_key] = float(last_price)
                    except (ValueError, TypeError):
                        logger.debug(f"get_current_prices: invalid last_price for {instrument_key}: {last_price}")
                        continue
        
        logger.debug(f"get_current_prices: fetched prices for {len(prices)}/{len(instruments)} instruments")
        return prices
        
    except Exception as e:
        logger.warning(f"get_current_prices: failed to fetch prices: {e}")
        return {}


def get_gtt_orders(kite: KiteConnect) -> list:
    """
    Fetch GTT (Good Till Triggered) orders data from Kite API.
    
    Uses kite.get_gtts() as the primary supported method.
    Returns a list of GTT orders, or empty list on error.
    
    Returns:
        List of GTT orders.
    """
    # Log kite object info
    logger.debug(f"get_gtt_orders: kite type={type(kite)}, id={id(kite)}")
    
    # Check if access token is set (boolean only, don't log the token value)
    has_token = hasattr(kite, 'access_token') and kite.access_token is not None
    logger.debug(f"get_gtt_orders: token set? {has_token}")
    
    # Log available GTT methods
    gtt_methods = [m for m in dir(kite) if 'gtt' in m.lower()]
    logger.debug(f"get_gtt_orders: available GTT methods: {gtt_methods}")
    try:
        # Call only kite.get_gtts() (primary supported method)
        gtt_response = kite.get_gtts()
        # Handle response
        if isinstance(gtt_response, list):
            logger.debug(f"get_gtt_orders: response is list with length={len(gtt_response)}")
            if len(gtt_response) > 0:
                first_item_keys = list(gtt_response[0].keys()) if isinstance(gtt_response[0], dict) else "not a dict"
                logger.debug(f"get_gtt_orders: first item keys: {first_item_keys}")
            return gtt_response
        else:
            # Response is not a list
            logger.warning(f"get_gtt_orders: unexpected response type={type(gtt_response)}")
            if isinstance(gtt_response, dict):
                logger.warning(f"get_gtt_orders: response dict keys: {list(gtt_response.keys())}")
            return []
            
    except Exception as e:
        logger.exception("get_gtt_orders: exception while fetching GTT orders")
        return []


def positions_to_dfs(positions: Dict[str, Any]) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Convert positions dict to DataFrames.
    
    Args:
        positions: Raw positions dict from Kite API
        
    Returns:
        Tuple of (day_df, net_df)
    """
    day = positions.get("day", [])
    net = positions.get("net", [])
    return _to_df(day), _to_df(net)


def margins_to_flat_df(margins: Dict[str, Any]) -> pd.DataFrame:
    """
    Flatten margins dict to a 1-row DataFrame (best-effort).
    Leaves nested dicts as columns containing dicts.
    
    Args:
        margins: Raw margins dict from Kite API
        
    Returns:
        DataFrame with flattened margin data
    """
    return _to_df(margins)


def snapshot(
    kite: KiteConnect,
    include_holdings: bool = True,
    include_orders: bool = False,
    segment: str = "equity",
) -> KiteSnapshot:
    """
    Pull a point-in-time snapshot of account state.
    
    Args:
        kite: Authenticated KiteConnect instance
        include_holdings: Whether to fetch holdings data
        include_orders: Whether to fetch orders data
        segment: Market segment for margins
        
    Returns:
        KiteSnapshot with all requested data
    """
    margins = fetch_margins(kite, segment=segment)
    positions = get_positions(kite)

    holdings = None
    if include_holdings:
        try:
            holdings = get_holdings(kite)
        except Exception:
            holdings = None

    orders = None
    if include_orders:
        try:
            orders = get_orders(kite)
        except Exception:
            orders = None

    return KiteSnapshot(
        as_of_utc=_now_utc_iso(),
        margins=margins,
        positions=positions,
        holdings=holdings,
        orders=orders,
    )
