"""
Validate extracted prices against overlay distances and RR. Used for confidence scoring.
"""
from __future__ import annotations

import logging
from typing import Optional

from .types import DraftPlanResult

logger = logging.getLogger(__name__)

PRICE_TOLERANCE = 1.0
RR_TOLERANCE = 0.3


def validate_distances(result: DraftPlanResult) -> bool:
    """
    Check that entry/sl/target satisfy overlay stop_distance and target_distance.
    SHORT: SL - Entry ≈ stop_distance, Entry - Target ≈ target_distance
    LONG:  Entry - SL ≈ stop_distance, Target - Entry ≈ target_distance
    """
    if result.entry is None or result.sl is None or result.target is None:
        return False
    if result.stop_distance is None or result.target_distance is None:
        return False
    e, s, t = result.entry, result.sl, result.target
    sd, td = result.stop_distance, result.target_distance
    if result.direction == "SHORT":
        ok_stop = abs((s - e) - sd) <= PRICE_TOLERANCE
        ok_target = abs((e - t) - td) <= PRICE_TOLERANCE
    elif result.direction == "LONG":
        ok_stop = abs((e - s) - sd) <= PRICE_TOLERANCE
        ok_target = abs((t - e) - td) <= PRICE_TOLERANCE
    else:
        ok_stop = abs(abs(s - e) - sd) <= PRICE_TOLERANCE
        ok_target = abs(abs(t - e) - td) <= PRICE_TOLERANCE
    return ok_stop and ok_target


def validate_rr(result: DraftPlanResult) -> bool:
    """Check that rr_computed matches rr_from_overlay within RR_TOLERANCE."""
    if result.rr_from_overlay is None or result.rr_computed is None:
        return False
    return abs(result.rr_computed - result.rr_from_overlay) <= RR_TOLERANCE


def validate_direction_consistency(result: DraftPlanResult) -> bool:
    """Direction must be LONG or SHORT and consistent with price ordering."""
    if result.direction not in ("LONG", "SHORT"):
        result.direction_consistent = False
        return False
    if result.entry is None or result.sl is None or result.target is None:
        result.direction_consistent = False
        return False
    e, s, t = result.entry, result.sl, result.target
    if result.direction == "LONG":
        result.direction_consistent = s < e and t > e
    else:
        result.direction_consistent = s > e and t < e
    return result.direction_consistent
