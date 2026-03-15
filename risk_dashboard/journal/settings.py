"""
Journal module settings: paths and constants.
"""
from pathlib import Path

# Project root = parent of risk_dashboard
def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _data_dir() -> Path:
    d = _project_root() / "data"
    d.mkdir(parents=True, exist_ok=True)
    return d


# SQLite DB path
JOURNAL_DB_PATH = _data_dir() / "journal.db"

# Screenshots stored under data/screenshots/YYYY-MM/
SCREENSHOTS_BASE = _data_dir() / "screenshots"


def SCREENSHOTS_DIR(YYYY_MM: str) -> Path:
    """Return directory for a given year-month (e.g. '2025-02'). Creates if missing."""
    p = SCREENSHOTS_BASE / YYYY_MM
    p.mkdir(parents=True, exist_ok=True)
    return p


# Autosync interval in Streamlit (seconds)
AUTOSYNC_INTERVAL_SECONDS = 60

# Sync window: only pull orders from last N days (today + yesterday = 2)
SYNC_DAYS_BACK = 2

