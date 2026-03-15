"""
Score confidence per field and overall. HIGH / MEDIUM / LOW.
"""
from __future__ import annotations

from .types import DraftPlanResult, ConfidenceLevel
from .validators import validate_distances, validate_rr, validate_direction_consistency


def score_field_confidence(result: DraftPlanResult) -> None:
    """Set result.field_confidence for each extracted field."""
    fc = result.field_confidence
    # Symbol: HIGH if present and looks like a name
    if result.symbol and len(result.symbol) > 1:
        fc["symbol"] = "HIGH" if len(result.symbol) > 3 else "MEDIUM"
    elif result.symbol:
        fc["symbol"] = "LOW"
    else:
        fc["symbol"] = "LOW"

    # Entry/SL/Target: depend on validation
    distances_ok = validate_distances(result)
    rr_ok = validate_rr(result)
    dir_ok = validate_direction_consistency(result)

    if result.entry is not None and result.sl is not None and result.target is not None:
        if distances_ok and dir_ok:
            fc["entry"] = fc["sl"] = fc["target"] = "HIGH"
        elif distances_ok or dir_ok:
            fc["entry"] = fc["sl"] = fc["target"] = "MEDIUM"
        else:
            fc["entry"] = fc["sl"] = fc["target"] = "LOW"
    else:
        fc["entry"] = fc["sl"] = fc["target"] = "LOW"

    if result.rr is not None:
        fc["rr"] = "HIGH" if rr_ok else ("MEDIUM" if result.rr_from_overlay or result.rr_computed else "LOW")
    else:
        fc["rr"] = "LOW"

    if result.direction in ("LONG", "SHORT"):
        fc["direction"] = "HIGH" if dir_ok else "MEDIUM"
    else:
        fc["direction"] = "LOW"


def score_overall_confidence(result: DraftPlanResult) -> None:
    """Set result.overall_confidence from field confidences (min / weighted)."""
    score_field_confidence(result)
    fc = result.field_confidence
    if not fc:
        result.overall_confidence = "LOW"
        return
    levels = list(fc.values())
    if any(c == "LOW" for c in levels):
        result.overall_confidence = "LOW"
    elif any(c == "MEDIUM" for c in levels):
        result.overall_confidence = "MEDIUM"
    else:
        result.overall_confidence = "HIGH"
