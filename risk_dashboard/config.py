"""
Configuration module - provides access to stored configuration.

This module provides a simple interface to the configuration storage system.
For production use, configuration is stored in SQLite and can be edited via the UI.
"""
from risk_dashboard.storage.store import (
    get_config,
    get_section_config,
    init_default_config,
)

# Initialize defaults on import
init_default_config()

# Convenience functions for common config values
def get_max_used_margin_pct() -> float:
    """Get maximum allowed margin utilization percentage."""
    return get_config("margins", "max_used_margin_pct", 0.66)


def get_margin_thresholds() -> tuple[float, float]:
    """Get margin color thresholds (green_max, yellow_max)."""
    green_max = get_config("margins", "green_max", 0.55)
    yellow_max = get_config("margins", "yellow_max", 0.66)
    return green_max, yellow_max


# Legacy constant for backward compatibility (deprecated - use get_max_used_margin_pct())
MAX_USED_MARGIN_PCT = get_max_used_margin_pct()
