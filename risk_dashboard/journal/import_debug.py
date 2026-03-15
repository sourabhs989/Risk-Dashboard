"""
Import debug: DB verification after historic upload. Temporary instrumentation.
"""
from __future__ import annotations

from typing import Any, Dict, List

from risk_dashboard.journal.db import get_journal_connection
from risk_dashboard.journal.settings import JOURNAL_DB_PATH


def get_import_debug_summary(symbols: List[str]) -> Dict[str, Any]:
    """
    Return DB path, execution counts by source, trade_id counts, and per-symbol
    source split + net qty. Use for UI and debugging upload landing.
    """
    db_path = str(JOURNAL_DB_PATH.resolve())
    out: Dict[str, Any] = {
        "db_path": db_path,
        "by_source": {},
        "trade_id_not_null_count": 0,
        "per_symbol": {},
    }
    with get_journal_connection() as conn:
        # Count by source
        rows = conn.execute(
            "SELECT source, COUNT(*) AS n FROM executions GROUP BY source"
        ).fetchall()
        for r in rows:
            out["by_source"][r["source"] or "NULL"] = r["n"]
        # Rows with trade_id set
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM executions WHERE trade_id IS NOT NULL AND trade_id != ''"
        ).fetchone()
        out["trade_id_not_null_count"] = row["n"] if row else 0
        # Per-symbol
        for sym in symbols:
            rows = conn.execute(
                """SELECT source, transaction_type, quantity
                   FROM executions WHERE tradingsymbol = ?""",
                (sym,),
            ).fetchall()
            csv_count = sum(1 for r in rows if (r["source"] or "").strip() == "csv_import")
            kite_count = sum(1 for r in rows if (r["source"] or "").strip() == "kite")
            buy_total = sum(r["quantity"] for r in rows if (r["transaction_type"] or "").upper() == "BUY")
            sell_total = sum(r["quantity"] for r in rows if (r["transaction_type"] or "").upper() == "SELL")
            out["per_symbol"][sym] = {
                "csv_import_rows": csv_count,
                "kite_rows": kite_count,
                "buy_total": buy_total,
                "sell_total": sell_total,
                "net_qty": buy_total - sell_total,
                "row_count": len(rows),
            }
    return out
