from dataclasses import dataclass
from typing import Any, Dict, Literal

Color = Literal["GREEN", "YELLOW", "RED"]


@dataclass(frozen=True)
class MarginDashboard:
    used_pct: float
    indicator: Color
    available_margin: float   # Kite UI "Available margin" (your payload: net)
    used_margin: float        # utilised.debits
    total_margin: float       # available_margin + used_margin


def _choose_indicator(used_pct: float, green_max: float, yellow_max: float) -> Color:
    if used_pct < green_max:
        return "GREEN"
    if used_pct <= yellow_max:
        return "YELLOW"
    return "RED"


def margin_dashboard_view(
    m: Dict[str, Any],
    *,
    green_max: float = 0.55,
    yellow_max: float = 0.66,
) -> MarginDashboard:
    """
    LOCKED to your payload + Kite UI logic:

    - Available margin (what Kite shows as "Available margin") = m["net"]
    - Used margin = m["utilised"]["debits"]
    - Total margin capacity = available_margin + used_margin
    - Used % = used_margin / total_margin

    Thresholds:
      GREEN  < green_max
      YELLOW <= yellow_max
      RED    > yellow_max
    """
    if not isinstance(m, dict):
        raise TypeError("Margins payload must be a dict")

    if "net" not in m:
        raise KeyError("Expected top-level key 'net' in margins payload (Kite UI Available margin).")

    utilised = m.get("utilised")
    if not isinstance(utilised, dict) or "debits" not in utilised:
        raise KeyError("Expected 'utilised.debits' in margins payload for Used margin.")

    available_margin = float(m["net"])
    used_margin = float(utilised["debits"])

    total_margin = available_margin + used_margin
    used_pct = (used_margin / total_margin) if total_margin > 0 else 0.0

    indicator = _choose_indicator(used_pct, green_max, yellow_max)

    return MarginDashboard(
        used_pct=used_pct,
        indicator=indicator,
        available_margin=available_margin,
        used_margin=used_margin,
        total_margin=total_margin,
    )
