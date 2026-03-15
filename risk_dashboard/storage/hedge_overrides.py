"""
Hedge override persistence and monthly purge logic.

Stores user overrides for hedge classification in JSON format.
Automatically purges overrides older than one month.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional

logger = logging.getLogger(__name__)

# Storage location: data/hedge_overrides.json
DATA_DIR = Path(__file__).resolve().parents[2] / "data"
OVERRIDES_FILE = DATA_DIR / "hedge_overrides.json"


def _ensure_data_dir() -> None:
    """Ensure data directory exists."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def _get_current_month() -> str:
    """Get current month in YYYY-MM format."""
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _load_overrides() -> Dict[str, Dict[str, any]]:
    """Load overrides from JSON file. Returns empty dict if file doesn't exist."""
    _ensure_data_dir()
    
    if not OVERRIDES_FILE.exists():
        return {
            "month": _get_current_month(),
            "overrides": {}
        }
    
    try:
        with open(OVERRIDES_FILE, "r") as f:
            data = json.load(f)
            return data
    except (json.JSONDecodeError, IOError) as e:
        logger.warning(f"Failed to load hedge overrides: {e}")
        return {
            "month": _get_current_month(),
            "overrides": {}
        }


def _save_overrides(data: Dict[str, any]) -> None:
    """Save overrides to JSON file."""
    _ensure_data_dir()
    
    try:
        with open(OVERRIDES_FILE, "w") as f:
            json.dump(data, f, indent=2)
    except IOError as e:
        logger.error(f"Failed to save hedge overrides: {e}")


def _purge_old_overrides(data: Dict[str, any]) -> Dict[str, any]:
    """
    Purge overrides from previous months.
    Returns updated data dict.
    """
    current_month = _get_current_month()
    stored_month = data.get("month", current_month)
    
    # If stored month is different from current month, purge all overrides
    if stored_month != current_month:
        logger.info(f"Purging hedge overrides from {stored_month} (current: {current_month})")
        return {
            "month": current_month,
            "overrides": {}
        }
    
    return data


def get_hedge_override(key: str) -> Optional[bool]:
    """
    Get hedge override for a given key.
    
    Args:
        key: Instrument key in format "EXCHANGE:TRADINGSYMBOL:PRODUCT" or "EXCHANGE:TRADINGSYMBOL"
    
    Returns:
        True if override says it's a hedge, False if override says it's not, None if no override
    """
    data = _load_overrides()
    data = _purge_old_overrides(data)
    
    overrides = data.get("overrides", {})
    override_entry = overrides.get(key)
    
    if override_entry is None:
        return None
    
    return override_entry.get("is_hedge")


def set_hedge_override(key: str, is_hedge: bool) -> None:
    """
    Set hedge override for a given key.
    
    Args:
        key: Instrument key in format "EXCHANGE:TRADINGSYMBOL:PRODUCT" or "EXCHANGE:TRADINGSYMBOL"
        is_hedge: True if user says it's a hedge, False if user says it's not
    """
    data = _load_overrides()
    data = _purge_old_overrides(data)
    
    # Ensure current month
    data["month"] = _get_current_month()
    
    if "overrides" not in data:
        data["overrides"] = {}
    
    data["overrides"][key] = {
        "is_hedge": is_hedge,
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    
    _save_overrides(data)
    logger.debug(f"Set hedge override for {key}: {is_hedge}")


def get_all_overrides() -> Dict[str, bool]:
    """
    Get all current overrides as a dict mapping key to is_hedge.
    Useful for batch application.
    """
    data = _load_overrides()
    data = _purge_old_overrides(data)
    
    overrides = data.get("overrides", {})
    return {
        key: entry.get("is_hedge")
        for key, entry in overrides.items()
    }
