"""
P1A canonical analytics settings + effective capital/risk (single contract).

Fallback order (documented in P1A_METRIC_CONTRACT.md):
- capital_base_rupees: analytics.capital_base_rupees → journal.manual_capital_value → open_exposure.risk_capital → 1_000_000
- risk_per_trade_pct: analytics.risk_per_trade_pct → journal.risk_per_trade_pct → 1.0
"""
from __future__ import annotations

from typing import Optional, Tuple

from risk_dashboard.storage.store import get_config

_DEFAULT_CAPITAL = 1_000_000.0
_DEFAULT_PCT = 1.0


def get_effective_capital_base_rupees() -> float:
    """Canonical capital base for R(c) and daily R denominator."""
    v = get_config("analytics", "capital_base_rupees", None)
    if v is not None and float(v) > 0:
        return float(v)
    v = get_config("journal", "manual_capital_value", None)
    if v is not None and float(v) > 0:
        return float(v)
    v = get_config("open_exposure", "risk_capital", None)
    if v is not None and float(v) > 0:
        return float(v)
    return _DEFAULT_CAPITAL


def get_effective_risk_per_trade_pct() -> float:
    """Risk per trade as percentage (e.g. 1.0 = 1%)."""
    v = get_config("analytics", "risk_per_trade_pct", None)
    if v is not None and float(v) > 0:
        return float(v)
    v = get_config("journal", "risk_per_trade_pct", None)
    if v is not None and float(v) > 0:
        return float(v)
    return _DEFAULT_PCT


def get_risk_per_trade_rupees_c() -> float:
    """1R in rupees for capital-based metrics: capital_base × pct / 100."""
    return get_effective_capital_base_rupees() * (get_effective_risk_per_trade_pct() / 100.0)


def get_effective_analytics_source() -> Tuple[str, str]:
    """Which config keys supplied capital and pct ('analytics'|'journal'|'open_exposure'|default)."""
    cap_src = "default"
    if get_config("analytics", "capital_base_rupees", None) is not None:
        cap_src = "analytics"
    elif get_config("journal", "manual_capital_value", None) is not None:
        cap_src = "journal"
    elif get_config("open_exposure", "risk_capital", None) is not None:
        cap_src = "open_exposure"
    pct_src = "default"
    if get_config("analytics", "risk_per_trade_pct", None) is not None:
        pct_src = "analytics"
    elif get_config("journal", "risk_per_trade_pct", None) is not None:
        pct_src = "journal"
    return cap_src, pct_src


# --- R(m) scaffolding: no historical basis yet ---
def get_margin_base_rupees_optional() -> Optional[float]:
    """
    Current-day margin base if caller provides none — do not use for historical R(m).
    Returns None until a persisted daily margin base exists.
    """
    return None


def get_risk_per_trade_rupees_m(margin_base_rupees: float) -> float:
    """1R in rupees for margin-based metrics (scaffold)."""
    if margin_base_rupees <= 0:
        return 0.0
    return margin_base_rupees * (get_effective_risk_per_trade_pct() / 100.0)


def r_multiple_m_optional(pnl: float, margin_base_rupees: Optional[float]) -> Optional[float]:
    if margin_base_rupees is None or margin_base_rupees <= 0:
        return None
    denom = get_risk_per_trade_rupees_m(margin_base_rupees)
    if denom <= 0:
        return None
    return pnl / denom
