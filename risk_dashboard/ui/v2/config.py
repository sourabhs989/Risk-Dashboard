"""
V2 UI configuration: thresholds and layout constants.
Centralized for easy tuning; no business logic.
"""
from __future__ import annotations

# Margin utilization (used/total %) — state for left border
MARGIN_GREEN_MAX_PCT = 40.0   # < 40% = green
MARGIN_AMBER_MAX_PCT = 65.0   # 40–65% = amber, > 65% = red

# Open risk (% of risk capital)
OPEN_RISK_GREEN_MAX_PCT = 2.0   # < 2% = green
OPEN_RISK_AMBER_MAX_PCT = 4.0   # 2–4% = amber, > 4% = red

# Positions without SL count
POSITIONS_WITHOUT_SL_GREEN_MAX = 0   # 0 = green
POSITIONS_WITHOUT_SL_AMBER_MAX = 1   # 1 = amber, >= 2 = red

# Per-position "high risk" badge when risk % of capital exceeds this
HIGH_RISK_PCT_THRESHOLD = 3.0

# Optional: open positions count amber when > this (0 = disabled)
OPEN_POSITIONS_AMBER_THRESHOLD = 0  # 0 = neutral only

# Daily loss (R multiples)
DEFAULT_RISK_CAPITAL = 1_000_000.0   # ₹10,00,000
# Deprecated for daily R / R(c): use analytics_settings.get_risk_per_trade_rupees_c()
RISK_PER_TRADE_PCT = 0.01
DAILY_LOSS_LIMIT_R = 3.0             # -3R daily stop
DAILY_R_AMBER_START = -2.0           # amber when daily R in [-3, -2)
DAILY_R_RED_AT = -3.0                # red at or below -3R

# Risk (R) per position severity
RISK_R_AMBER_THRESHOLD = 1.0         # show amber badge when riskR > 1
RISK_R_RED_THRESHOLD = 2.0           # show red badge when riskR > 2


def margin_state(used_pct: float) -> str:
    """Return GREEN | AMBER | RED for margin utilization (0–100)."""
    if used_pct < MARGIN_GREEN_MAX_PCT:
        return "GREEN"
    if used_pct <= MARGIN_AMBER_MAX_PCT:
        return "AMBER"
    return "RED"


def open_risk_state(exposure_pct: float) -> str:
    """Return GREEN | AMBER | RED for open risk % of risk capital."""
    if exposure_pct < OPEN_RISK_GREEN_MAX_PCT:
        return "GREEN"
    if exposure_pct <= OPEN_RISK_AMBER_MAX_PCT:
        return "AMBER"
    return "RED"


def positions_without_sl_state(count: int) -> str:
    """Return GREEN | AMBER | RED for count of positions without SL."""
    if count <= POSITIONS_WITHOUT_SL_GREEN_MAX:
        return "GREEN"
    if count <= POSITIONS_WITHOUT_SL_AMBER_MAX:
        return "AMBER"
    return "RED"


def is_high_risk_position(risk_pct_of_capital: float) -> bool:
    """True if position risk % exceeds threshold."""
    return risk_pct_of_capital > HIGH_RISK_PCT_THRESHOLD


def daily_r_state(daily_r: float) -> str:
    """Return GREEN | AMBER | RED for daily R. >=0 green, [-2,-3) amber, <=-3 red."""
    if daily_r >= 0:
        return "GREEN"
    if daily_r >= DAILY_R_AMBER_START:  # e.g. -2 > daily_r >= -3
        return "AMBER"
    return "RED"


def daily_loss_guardrail_label(daily_r: float) -> str:
    """OK | NEAR | HIT for Guardrails Snapshot."""
    if daily_r >= 0:
        return "OK"
    if daily_r > DAILY_R_RED_AT:  # between -3 and 0
        return "NEAR"
    return "HIT"


def open_risk_guardrail_label(open_risk_pct: float) -> str:
    """OK | HIGH for Guardrails Snapshot (from open risk %)."""
    if open_risk_pct < OPEN_RISK_AMBER_MAX_PCT:
        return "OK"
    return "HIGH"


def sl_coverage_guardrail_label(positions_without_sl: int) -> str:
    """OK | BAD for Guardrails Snapshot."""
    if positions_without_sl == 0:
        return "OK"
    return "BAD"
