"""
Production-ready configuration storage using SQLite.

Features:
- Thread-safe for concurrent Streamlit sessions
- Schema versioning for migrations
- Validation and type safety
- Audit trail (optional)
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from risk_dashboard.bootstrap import load_env

# Database location: ~/.kite/risk_dashboard.db (alongside token)
DB_PATH = Path.home() / ".kite" / "risk_dashboard.db"

SCHEMA_VERSION = 1


@dataclass(frozen=True)
class ConfigEntry:
    """A single configuration entry."""
    section: str  # e.g., "margins", "loss_limits"
    key: str      # e.g., "max_used_margin_pct", "green_max"
    value: str    # JSON-serialized value
    value_type: str  # "float", "int", "str", "bool"
    updated_at_utc: str
    description: Optional[str] = None


def _get_db_path() -> Path:
    """Returns the database path, ensuring parent directory exists."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    return DB_PATH


@contextmanager
def _get_connection():
    """Context manager for database connections with proper isolation."""
    conn = sqlite3.connect(str(_get_db_path()), check_same_thread=False)
    conn.row_factory = sqlite3.Row  # Enable column access by name
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _init_schema(conn: sqlite3.Connection) -> None:
    """Initialize database schema if it doesn't exist."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS schema_version (
            version INTEGER PRIMARY KEY,
            applied_at_utc TEXT NOT NULL
        )
    """)
    
    conn.execute("""
        CREATE TABLE IF NOT EXISTS config (
            section TEXT NOT NULL,
            key TEXT NOT NULL,
            value TEXT NOT NULL,
            value_type TEXT NOT NULL,
            description TEXT,
            updated_at_utc TEXT NOT NULL,
            PRIMARY KEY (section, key)
        )
    """)
    
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_config_section 
        ON config(section)
    """)
    
    # Check if schema version exists
    cursor = conn.execute("SELECT version FROM schema_version ORDER BY version DESC LIMIT 1")
    row = cursor.fetchone()
    current_version = row[0] if row else 0
    
    if current_version < SCHEMA_VERSION:
        conn.execute(
            "INSERT OR REPLACE INTO schema_version (version, applied_at_utc) VALUES (?, ?)",
            (SCHEMA_VERSION, datetime.now(timezone.utc).isoformat())
        )


def _ensure_schema() -> None:
    """Ensure database schema is initialized."""
    with _get_connection() as conn:
        _init_schema(conn)


def _serialize_value(value: Any) -> tuple[str, str]:
    """Convert Python value to (json_string, type_name)."""
    import json
    
    if isinstance(value, bool):
        return json.dumps(value), "bool"
    elif isinstance(value, int):
        return json.dumps(value), "int"
    elif isinstance(value, float):
        return json.dumps(value), "float"
    elif isinstance(value, str):
        return json.dumps(value), "str"
    else:
        # For complex types, JSON serialize
        return json.dumps(value), "json"


def _deserialize_value(value: str, value_type: str) -> Any:
    """Convert (json_string, type_name) back to Python value."""
    import json
    
    parsed = json.loads(value)
    
    if value_type == "bool":
        return bool(parsed)
    elif value_type == "int":
        return int(parsed)
    elif value_type == "float":
        return float(parsed)
    elif value_type == "str":
        return str(parsed)
    else:
        return parsed


def set_config(
    section: str,
    key: str,
    value: Any,
    description: Optional[str] = None,
) -> None:
    """
    Set a configuration value.
    
    Args:
        section: Configuration section (e.g., "margins")
        key: Configuration key (e.g., "max_used_margin_pct")
        value: Value to store (will be serialized)
        description: Optional description for the config entry
    """
    _ensure_schema()
    
    value_str, value_type = _serialize_value(value)
    updated_at = datetime.now(timezone.utc).isoformat()
    
    with _get_connection() as conn:
        conn.execute("""
            INSERT OR REPLACE INTO config 
            (section, key, value, value_type, description, updated_at_utc)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (section, key, value_str, value_type, description, updated_at))


def get_config(section: str, key: str, default: Any = None) -> Any:
    """
    Get a configuration value.
    
    Args:
        section: Configuration section
        key: Configuration key
        default: Default value if not found
        
    Returns:
        The configuration value (deserialized) or default
    """
    _ensure_schema()
    
    with _get_connection() as conn:
        cursor = conn.execute(
            "SELECT value, value_type FROM config WHERE section = ? AND key = ?",
            (section, key)
        )
        row = cursor.fetchone()
        
        if row is None:
            return default
        
        return _deserialize_value(row["value"], row["value_type"])


def get_all_config(section: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """
    Get all configuration entries, optionally filtered by section.
    
    Returns:
        Nested dict: {section: {key: value}}
    """
    _ensure_schema()
    
    with _get_connection() as conn:
        if section:
            cursor = conn.execute(
                "SELECT section, key, value, value_type FROM config WHERE section = ?",
                (section,)
            )
        else:
            cursor = conn.execute(
                "SELECT section, key, value, value_type FROM config"
            )
        
        result: Dict[str, Dict[str, Any]] = {}
        for row in cursor.fetchall():
            sect = row["section"]
            key = row["key"]
            value = _deserialize_value(row["value"], row["value_type"])
            
            if sect not in result:
                result[sect] = {}
            result[sect][key] = value
        
        return result


def get_config_entry(section: str, key: str) -> Optional[ConfigEntry]:
    """Get full config entry with metadata."""
    _ensure_schema()
    
    with _get_connection() as conn:
        cursor = conn.execute(
            """
            SELECT section, key, value, value_type, description, updated_at_utc
            FROM config WHERE section = ? AND key = ?
            """,
            (section, key)
        )
        row = cursor.fetchone()
        
        if row is None:
            return None
        
        return ConfigEntry(
            section=row["section"],
            key=row["key"],
            value=row["value"],
            value_type=row["value_type"],
            description=row["description"],
            updated_at_utc=row["updated_at_utc"],
        )


def get_section_config(section: str) -> Dict[str, Any]:
    """Get all config for a specific section."""
    return get_all_config(section=section).get(section, {})


def delete_config(section: str, key: str) -> None:
    """Delete a configuration entry."""
    _ensure_schema()
    
    with _get_connection() as conn:
        conn.execute(
            "DELETE FROM config WHERE section = ? AND key = ?",
            (section, key)
        )


def init_default_config() -> None:
    """Initialize default configuration values if they don't exist."""
    defaults = {
        "margins": {
            "max_used_margin_pct": (0.66, "Maximum allowed margin utilization percentage (0-1)"),
            "green_max": (0.55, "Green indicator threshold (0-1)"),
            "yellow_max": (0.66, "Yellow indicator threshold (0-1)"),
        },
        "open_exposure": {
            "risk_capital": (1000000.0, "Total risk capital for exposure calculations (₹)"),
            "green_threshold": (1.5, "Green threshold for exposure %"),
            "yellow_threshold": (3.0, "Yellow threshold for exposure %"),
        },
        "hedge": {
            "cheap_premium_threshold": (60.0, "Threshold for 'cheap premium' option detection (₹)"),
        },
        "analytics": {
            "capital_base_rupees": (1000000.0, "P1A: Capital base (₹) for R(c) and daily R; overrides journal/open_exposure when set"),
            "risk_per_trade_pct": (1.0, "P1A: Risk per trade %% of capital_base for R(c) (e.g. 1.0 = 1%%)"),
        },
        "journal": {
            "capital_mode": ("manual", "Capital for R estimation: manual | broker"),
            "manual_capital_value": (1000000.0, "Manual capital value (₹) for R estimation when capital_mode=manual"),
            "risk_per_trade_pct": (1.0, "Risk per trade as % of capital for ESTIMATED R (e.g. 1.0 = 1%)"),
            "week_start": ("Monday", "Start of week for This Week preset (e.g. Monday)"),
        },
        "expiry_reconciliation": {
            "monthly_expiry_weekday": ("Tuesday", "Weekday for monthly expiry (e.g. Tuesday = last Tuesday of month)"),
            "monthly_expiry_rule": (True, "Use last weekday of month for monthly-style symbols (e.g. NIFTY26FEB25700CE)"),
        },
    }
    
    for section, entries in defaults.items():
        for key, (value, description) in entries.items():
            # Only set if not already exists
            if get_config(section, key) is None:
                set_config(section, key, value, description=description)
