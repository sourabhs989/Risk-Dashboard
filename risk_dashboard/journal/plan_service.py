"""
Plan service: CRUD for trade plans; computed fields (planned_rr, max_risk_rupees); screenshot save.
"""
from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO, List, Optional, Tuple

from risk_dashboard.journal.models import TradePlanRow
from risk_dashboard.journal.repository import JournalRepository
from risk_dashboard.journal.settings import SCREENSHOTS_DIR

logger = logging.getLogger(__name__)


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def compute_planned_metrics(
    planned_entry: float,
    planned_sl: float,
    planned_target: float,
    planned_lots: int = 1,
    qty_per_lot: int = 1,
) -> Tuple[Optional[float], Optional[float], Optional[float], Optional[float]]:
    """
    Returns (planned_risk_rupees, max_reward_rupees, planned_rr, max_risk_rupees).
    - planned_risk_rupees = abs(entry - sl) * lots * qty_per_lot
    - max_reward_rupees = abs(target - entry) * lots * qty_per_lot
    - planned_rr = max_reward_rupees / planned_risk_rupees if risk > 0 else None
    - max_risk_rupees = planned_risk_rupees (alias for compatibility)
    Uses abs() so it works for LONG and SHORT. If SL or entry missing/0, returns None where needed.
    """
    total_qty = max(1, planned_lots) * max(1, qty_per_lot)
    risk_per_unit = abs(planned_entry - planned_sl) if (planned_entry and planned_sl) else 0.0
    reward_per_unit = abs(planned_target - planned_entry) if (planned_entry and planned_target) else 0.0
    planned_risk_rupees = round(risk_per_unit * total_qty, 2) if risk_per_unit else None
    max_reward_rupees = round(reward_per_unit * total_qty, 2) if reward_per_unit else None
    planned_rr = (
        round(max_reward_rupees / planned_risk_rupees, 4)
        if (planned_risk_rupees and planned_risk_rupees > 0 and max_reward_rupees is not None)
        else None
    )
    return planned_risk_rupees, max_reward_rupees, planned_rr, planned_risk_rupees


def create_plan(
    planned_date: str,
    tradingsymbol: str,
    direction: str,
    planned_entry: float,
    planned_sl: float,
    planned_target: float,
    planned_lots: int = 1,
    qty_per_lot: int = 1,
    strategy_label: str = "",
    notes: str = "",
    mistakes: str = "",
    symbol_family: Optional[str] = None,
    trade_id: Optional[int] = None,
    stable_trade_id: Optional[str] = None,
    repo: Optional[JournalRepository] = None,
    exchange: Optional[str] = None,
) -> Tuple[int, Optional[float], Optional[float], Optional[float]]:
    """
    Create trade plan; compute and store planned_risk_rupees, max_reward_rupees, planned_rr.
    Upserts strategy_label into strategy_labels. Returns (plan_id, planned_rr, planned_risk_rupees, max_reward_rupees).
    """
    repo = repo or JournalRepository()
    planned_risk, max_reward, rr, max_risk = compute_planned_metrics(
        planned_entry, planned_sl, planned_target, planned_lots, qty_per_lot
    )
    if strategy_label and strategy_label.strip():
        repo.upsert_strategy_label(strategy_label.strip())
    plan_id = repo.create_plan(
        planned_date=planned_date,
        exchange=exchange or "",
        tradingsymbol=tradingsymbol,
        direction=direction,
        planned_entry=planned_entry,
        planned_sl=planned_sl,
        planned_target=planned_target,
        planned_lots=planned_lots,
        qty_per_lot=qty_per_lot,
        strategy_label=strategy_label.strip(),
        notes=notes,
        mistakes=mistakes,
        symbol_family=symbol_family,
        trade_id=trade_id,
        stable_trade_id=stable_trade_id,
        planned_rr=rr,
        planned_risk_rupees=planned_risk,
        max_reward_rupees=max_reward,
        max_risk_rupees=max_risk,
        screenshot_path=None,
        screenshot_added_at=None,
    )
    logger.info("plan_service: plan created id=%s", plan_id)
    return plan_id, rr, planned_risk, max_reward


def update_plan(
    plan_id: int,
    *,
    planned_date: Optional[str] = None,
    tradingsymbol: Optional[str] = None,
    direction: Optional[str] = None,
    planned_entry: Optional[float] = None,
    planned_sl: Optional[float] = None,
    planned_target: Optional[float] = None,
    planned_lots: Optional[int] = None,
    qty_per_lot: Optional[int] = None,
    strategy_label: Optional[str] = None,
    notes: Optional[str] = None,
    mistakes: Optional[str] = None,
    repo: Optional[JournalRepository] = None,
) -> None:
    """Update plan; if entry/sl/target/lots change, recompute risk/reward/rr."""
    repo = repo or JournalRepository()
    plan = repo.get_plan_by_id(plan_id)
    if not plan:
        return
    entry = planned_entry if planned_entry is not None else plan.planned_entry
    sl = planned_sl if planned_sl is not None else plan.planned_sl
    target = planned_target if planned_target is not None else plan.planned_target
    lots = planned_lots if planned_lots is not None else plan.planned_lots
    qty_per = qty_per_lot if qty_per_lot is not None else plan.qty_per_lot
    planned_risk, max_reward, rr, _ = compute_planned_metrics(entry, sl, target, lots, qty_per)
    if strategy_label and strategy_label.strip():
        repo.upsert_strategy_label(strategy_label.strip())
    repo.update_plan(
        plan_id,
        planned_date=planned_date,
        tradingsymbol=tradingsymbol,
        direction=direction,
        planned_entry=planned_entry,
        planned_sl=planned_sl,
        planned_target=planned_target,
        planned_lots=planned_lots,
        qty_per_lot=qty_per_lot,
        strategy_label=strategy_label,
        notes=notes,
        mistakes=mistakes,
        planned_rr=rr,
        planned_risk_rupees=planned_risk,
        max_reward_rupees=max_reward,
        max_risk_rupees=planned_risk,
    )
    logger.info("plan_service: plan updated id=%s", plan_id)


def save_screenshot_for_plan(
    plan_id: int,
    file_data: BinaryIO,
    filename: Optional[str] = None,
    repo: Optional[JournalRepository] = None,
) -> str:
    """
    Save uploaded file to data/screenshots/YYYY-MM/plan_<plan_id>_<timestamp>.<ext>.
    Update plan's screenshot_path and screenshot_added_at; return the stored relative path.
    """
    repo = repo or JournalRepository()
    plan = repo.get_plan_by_id(plan_id)
    if not plan:
        raise ValueError(f"Plan id {plan_id} not found")
    planned_date = plan.planned_date
    if planned_date and len(planned_date) >= 7:
        yyyy_mm = planned_date[:7]
    else:
        yyyy_mm = datetime.now(timezone.utc).strftime("%Y-%m")
    dir_path = SCREENSHOTS_DIR(yyyy_mm)
    ext = "png"
    if filename:
        m = re.search(r"\.([a-zA-Z]+)$", filename)
        if m:
            ext = m.group(1).lower() or "png"
    safe_ext = "png" if ext in ("png", "jpg", "jpeg", "gif", "webp") else "png"
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    unique = uuid.uuid4().hex[:8]
    fname = f"plan_{plan_id}_{ts}.{safe_ext}"
    full_path = dir_path / fname
    full_path.write_bytes(file_data.read())
    relative_path = f"{yyyy_mm}/{fname}"
    now_utc = datetime.now(timezone.utc).isoformat()
    repo.update_plan(plan_id, screenshot_path=relative_path, screenshot_added_at=now_utc)
    logger.info("plan_service: screenshot saved path=%s", relative_path)
    return relative_path


def get_plans_for_month(
    year_month: str,
    repo: Optional[JournalRepository] = None,
) -> List[TradePlanRow]:
    """Plans for a given YYYY-MM. from_date=YYYY-MM-01, to_date=last day of month."""
    repo = repo or JournalRepository()
    from_date = f"{year_month}-01"
    import calendar
    try:
        y, m = int(year_month[:4]), int(year_month[5:7])
        last_day = calendar.monthrange(y, m)[1]
        to_date = f"{y}-{m:02d}-{last_day}"
    except Exception:
        to_date = from_date
    return repo.get_plans(from_date=from_date, to_date=to_date)


def get_plan_by_id(plan_id: int, repo: Optional[JournalRepository] = None) -> Optional[TradePlanRow]:
    return (repo or JournalRepository()).get_plan_by_id(plan_id)


def delete_plan(plan_id: int, repo: Optional[JournalRepository] = None) -> None:
    (repo or JournalRepository()).delete_plan(plan_id)
    logger.info("plan_service: plan deleted id=%s", plan_id)


def resolve_screenshot_full_path(relative_path: Optional[str]) -> Optional[Path]:
    """Turn relative path (e.g. 2025-02/plan_1_....png) into full path under data/screenshots."""
    if not relative_path:
        return None
    from risk_dashboard.journal.settings import SCREENSHOTS_BASE
    return SCREENSHOTS_BASE / relative_path
