"""
Journal module: trade journaling for F&O (executions sync, trade grouping, plans, screenshots).

Layers:
- repository: SQLite persistence (swappable)
- sync_service: Kite → executions
- trade_service: executions → grouped trades
- plan_service: trade plans CRUD + screenshot handling
- UI: risk_dashboard.ui.pages.journal
"""

from risk_dashboard.journal.models import (
    ExecutionRow,
    TradeRow,
    TradePlanRow,
)
from risk_dashboard.journal.settings import (
    JOURNAL_DB_PATH,
    SCREENSHOTS_DIR,
    AUTOSYNC_INTERVAL_SECONDS,
)
from risk_dashboard.journal.db import init_journal_db, get_journal_connection
from risk_dashboard.journal.repository import JournalRepository

__all__ = [
    "ExecutionRow",
    "TradeRow",
    "TradePlanRow",
    "JOURNAL_DB_PATH",
    "SCREENSHOTS_DIR",
    "AUTOSYNC_INTERVAL_SECONDS",
    "init_journal_db",
    "get_journal_connection",
    "JournalRepository",
]
