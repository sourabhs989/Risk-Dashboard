"""
Result types for the screenshot interpreter. All extraction and confidence live here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional


ConfidenceLevel = str  # "HIGH" | "MEDIUM" | "LOW"


@dataclass
class FieldEvidence:
    """Evidence snippet for one extracted field (for debugging and user trust)."""
    field_name: str
    raw_text: str
    source_region: str  # e.g. "top_left", "right_scale", "overlay"


@dataclass
class DraftPlanResult:
    """
    Result of interpreting a TradingView-style chart screenshot.
    All fields may be None if extraction failed or was low-confidence.
    """
    # Extracted fields (user can edit before saving)
    symbol: Optional[str] = None
    entry: Optional[float] = None
    sl: Optional[float] = None
    target: Optional[float] = None
    rr: Optional[float] = None
    direction: Optional[str] = None  # "LONG" | "SHORT" | "UNKNOWN"

    # Validation (from overlay: Stop: X, Target: Y, Risk/Reward Ratio: Z)
    stop_distance: Optional[float] = None
    target_distance: Optional[float] = None
    rr_from_overlay: Optional[float] = None

    # Computed validation (entry/sl/target should satisfy these)
    rr_computed: Optional[float] = None
    direction_consistent: Optional[bool] = None  # True if LONG/SHORT inference matched overlay

    # Confidence
    overall_confidence: ConfidenceLevel = "LOW"
    field_confidence: Dict[str, ConfidenceLevel] = field(default_factory=dict)

    # Evidence (why we think this)
    evidence: List[FieldEvidence] = field(default_factory=list)

    def to_draft_dict(self, planned_date: str) -> dict:
        """Convert to draft plan dict for UI (session_state draft)."""
        return {
            "id": None,  # UI will set
            "planned_date": planned_date,
            "tradingsymbol": self.symbol or "",
            "direction": self.direction if self.direction in ("LONG", "SHORT") else "LONG",
            "strategy_label": "",
            "planned_lots": 1,
            "qty_per_lot": 1,
            "planned_entry": float(self.entry) if self.entry is not None else 0.0,
            "planned_sl": float(self.sl) if self.sl is not None else 0.0,
            "planned_target": float(self.target) if self.target is not None else 0.0,
            "notes": "",
            "_interpretation_result": self,
        }
