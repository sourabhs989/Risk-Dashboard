"""
Deterministic nudge engine: priority + scoring + anti-repeat.
No LLM; stateful via persisted memory (config).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional

from risk_dashboard.ui.v2.config import (
    OPEN_RISK_AMBER_MAX_PCT,
    MARGIN_AMBER_MAX_PCT,
    DAILY_LOSS_LIMIT_R,
    DAILY_R_AMBER_START,
    RISK_R_AMBER_THRESHOLD,
)
from risk_dashboard.storage.store import get_config, set_config


NUDGE_COOLDOWN_MINUTES = 15
NUDGE_SCORE_BUMP_TO_REPEAT = 15


@dataclass
class NudgeState:
    """Inputs from Control Center computations."""
    positions_without_sl: int
    positions_partially_protected: int = 0  # has SL but unprotected_qty > 0
    open_risk_total: float = 0.0
    open_risk_pct: float = 0.0
    margin_utilized_pct: float = 0.0
    daily_realized_pnl: float = 0.0
    daily_R: float = 0.0
    trades_closed_today: int = 0
    wins_today: int = 0
    losses_today: int = 0
    consecutive_losses_today: int = 0
    has_high_risk_r_position: bool = False
    last_trade_was_loss: bool = False
    minutes_since_last_trade: Optional[float] = None
    newest_position_minutes_ago: Optional[float] = None


@dataclass
class NudgeMemory:
    """Persisted to config for anti-repeat."""
    last_nudge_type: str
    last_nudge_severity: str
    last_nudge_score: float
    last_shown_at: str  # ISO UTC


@dataclass
class NudgeResult:
    """Structured nudge output."""
    severity: str  # "green" | "amber" | "red"
    title: Optional[str] = None
    primary: str = ""
    secondary: List[str] = field(default_factory=list)
    type: str = "DEFAULT"
    score: float = 0.0


def _score(state: NudgeState) -> float:
    """Deterministic score 0–100."""
    s = 0.0
    # +30 per position without SL (cap 60)
    s += min(60, state.positions_without_sl * 30)
    # +10 per partially protected position (cap 20)
    s += min(20, state.positions_partially_protected * 10)
    # +60 if daily_R <= -3
    if state.daily_R <= -3:
        s += 60
    # +25 if daily_R in (-3, -2]
    elif state.daily_R <= -2:
        s += 25
    # +15 if consecutive losses >= 2
    if state.consecutive_losses_today >= 2:
        s += 15
    # +20 if any position riskR > 1
    if state.has_high_risk_r_position:
        s += 20
    # +15 if margin > 65%
    if state.margin_utilized_pct > 65:
        s += 15
    # +10 if open_risk_pct > 4%
    if state.open_risk_pct > 4:
        s += 10
    return min(100.0, s)


def _score_to_severity(score: float) -> str:
    if score <= 24:
        return "green"
    if score <= 59:
        return "amber"
    return "red"


def _get_memory() -> Optional[NudgeMemory]:
    t = get_config("nudge", "last_nudge_type", None)
    if t is None:
        return None
    return NudgeMemory(
        last_nudge_type=str(t),
        last_nudge_severity=str(get_config("nudge", "last_nudge_severity", "green")),
        last_nudge_score=float(get_config("nudge", "last_nudge_score", 0)),
        last_shown_at=str(get_config("nudge", "last_shown_at", "")),
    )


def _set_memory(result: NudgeResult) -> None:
    set_config("nudge", "last_nudge_type", result.type)
    set_config("nudge", "last_nudge_severity", result.severity)
    set_config("nudge", "last_nudge_score", result.score)
    set_config("nudge", "last_shown_at", datetime.now(timezone.utc).isoformat())


def _should_suppress_repeat(result: NudgeResult, memory: Optional[NudgeMemory]) -> bool:
    """True if we should suppress and show DEFAULT instead (anti-repeat)."""
    if memory is None:
        return False
    if result.type != memory.last_nudge_type:
        return False  # different type, show it
    # Same type: allow if severity increased
    sev_order = ("green", "amber", "red")
    if sev_order.index(result.severity) > sev_order.index(memory.last_nudge_severity):
        return False
    # Allow if score increased by >= 15
    if result.score >= memory.last_nudge_score + NUDGE_SCORE_BUMP_TO_REPEAT:
        return False
    # Check cooldown: 15 minutes
    try:
        shown = datetime.fromisoformat(memory.last_shown_at.replace("Z", "+00:00"))
        delta_min = (datetime.now(timezone.utc) - shown).total_seconds() / 60
        if delta_min >= NUDGE_COOLDOWN_MINUTES:
            return False  # cooldown passed, allow repeat
    except Exception:
        pass
    return True  # suppress repeat


def _pick_primary_type(state: NudgeState) -> tuple[str, dict]:
    """Priority order; returns (type, template_vars)."""
    vars_: dict = {
        "daily_R": f"{state.daily_R:+.2f}",
        "count": str(state.positions_without_sl),
        "partial_count": str(state.positions_partially_protected),
        "streak": str(state.consecutive_losses_today),
        "open_risk_pct": f"{state.open_risk_pct:.1f}",
    }
    # 1
    if state.daily_R <= -3:
        return "DAILY_STOP_HIT", vars_
    # 2
    if state.daily_R <= -2:
        return "DAILY_CAUTION", vars_
    # 3
    if state.positions_without_sl > 0:
        return "NO_SL", vars_
    # 4 - Partially protected (has SL but unprotected qty > 0)
    if state.positions_partially_protected > 0:
        return "PARTIAL_SL", vars_
    # 5 - COOLDOWN_AFTER_LOSS: need last trade loss + new position within 10 min (skip if no data)
    if state.last_trade_was_loss and state.newest_position_minutes_ago is not None and state.newest_position_minutes_ago <= 10:
        return "COOLDOWN_AFTER_LOSS", vars_
    # 6
    if state.consecutive_losses_today >= 2:
        return "LOSS_STREAK", vars_
    # 7
    if state.open_risk_pct > OPEN_RISK_AMBER_MAX_PCT:
        return "HIGH_OPEN_RISK", vars_
    # 8
    if state.margin_utilized_pct > MARGIN_AMBER_MAX_PCT:
        return "MARGIN_HIGH", vars_
    # 9
    return "DEFAULT", vars_


def _templates(nudge_type: str, vars_: dict) -> tuple[str, List[str]]:
    """(primary, secondary) message strings."""
    d = vars_
    templates = {
        "DAILY_STOP_HIT": (
            f"Daily stop hit ({d['daily_R']}R). Stop trading for the day.",
            ["Review today's biggest mistake in Journal.", "Resume tomorrow."],
        ),
        "DAILY_CAUTION": (
            f"You're in caution zone ({d['daily_R']}R). Pause and avoid new trades.",
            ["If you trade, reduce size to 0.5R.", "Wait 15 minutes before next decision."],
        ),
        "NO_SL": (
            f"Add SL to {d['count']} position(s) before adding size."
            + (f" {d.get('partial_count', '0')} position(s) partially protected — extend SL." if int(d.get("partial_count", 0)) > 0 else ""),
            ["Open risk excludes SL-missing positions.", "Extend SL to cover remaining qty on partially protected positions."]
            if int(d.get("partial_count", 0)) > 0
            else ["Open risk excludes SL-missing positions.", "Fix SL first, then reassess risk."],
        ),
        "PARTIAL_SL": (
            f"{d['partial_count']} position(s) partially protected — extend SL to cover remaining qty.",
            ["Some quantity is not covered by stop-loss.", "Add or extend SL before adding size."],
        ),
        "COOLDOWN_AFTER_LOSS": (
            "Last trade was a loss. Wait before opening a new position.",
            ["Avoid taking trades immediately after a loss."],
        ),
        "LOSS_STREAK": (
            f"{d['streak']} losses in a row. Reduce size or pause.",
            ["Avoid taking trades immediately after a loss."],
        ),
        "HIGH_OPEN_RISK": (
            f"Open risk is high ({d['open_risk_pct']}%). Avoid adding new exposure.",
            [],
        ),
        "MARGIN_HIGH": (
            "Margin utilization is high. Avoid adding new exposure.",
            [],
        ),
        "DEFAULT": (
            "All clear. Stay within plan.",
            [],
        ),
    }
    primary, secondary = templates.get(nudge_type, templates["DEFAULT"])
    return primary, secondary[:2]  # cap 2 bullets


def compute_nudge(state: NudgeState) -> NudgeResult:
    """
    Compute nudge: score, priority type, anti-repeat, templates.
    Persists memory after returning (caller may use result to render).
    """
    score = _score(state)
    severity = _score_to_severity(score)
    nudge_type, template_vars = _pick_primary_type(state)
    primary, secondary = _templates(nudge_type, template_vars)

    # Override severity by type for critical cases
    if nudge_type == "DAILY_STOP_HIT":
        severity = "red"
    elif nudge_type == "DAILY_CAUTION":
        severity = "amber"
    elif nudge_type == "NO_SL":
        severity = "red" if state.positions_without_sl >= 2 else "amber"
    elif nudge_type == "PARTIAL_SL":
        severity = "amber"

    result = NudgeResult(
        severity=severity,
        title=None,
        primary=primary,
        secondary=secondary,
        type=nudge_type,
        score=score,
    )

    memory = _get_memory()
    if _should_suppress_repeat(result, memory):
        return NudgeResult(
            severity="green",
            title=None,
            primary="All clear. Stay within plan.",
            secondary=[],
            type="DEFAULT",
            score=score,
        )
    _set_memory(result)
    return result
