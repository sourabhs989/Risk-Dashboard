"""
Parse OCR text from TradingView regions: symbol, overlay metrics (Stop/Target/RR), price candidates.
"""
from __future__ import annotations

import re
import logging
from typing import Dict, List, Optional, Tuple

from .types import DraftPlanResult, FieldEvidence

logger = logging.getLogger(__name__)


# Regex for overlay: "Stop: 25.85 (2.51%)" or "Stop: 25.85"
RE_STOP = re.compile(r"Stop\s*:\s*([\d,]+\.?\d*)", re.I)
RE_TARGET = re.compile(r"Target\s*:\s*([\d,]+\.?\d*)", re.I)
RE_RR = re.compile(r"Risk[/\s]*Reward\s*(?:Ratio)?\s*:\s*([\d,]+\.?\d*)", re.I)
# Price-like numbers (e.g. 1029.65, 1055.50)
RE_PRICE = re.compile(r"\b(\d{1,3}(?:,\d{3})*(?:\.\d{2,})?|\d+\.\d{2,})\b")


def parse_overlay_metrics(overlay_text: str) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """Extract stop_distance, target_distance, rr_from_overlay from overlay region text."""
    stop_distance = target_distance = rr_overlay = None
    if not overlay_text:
        return stop_distance, target_distance, rr_overlay
    m = RE_STOP.search(overlay_text)
    if m:
        try:
            stop_distance = float(m.group(1).replace(",", ""))
        except ValueError:
            pass
    m = RE_TARGET.search(overlay_text)
    if m:
        try:
            target_distance = float(m.group(1).replace(",", ""))
        except ValueError:
            pass
    m = RE_RR.search(overlay_text)
    if m:
        try:
            rr_overlay = float(m.group(1).replace(",", ""))
        except ValueError:
            pass
    return stop_distance, target_distance, rr_overlay


def parse_symbol(top_left_text: str) -> Optional[str]:
    """
    Extract symbol from top-left: most prominent uppercase token group.
    Example: "LODHA DEVELOPERS" from "LODHA DEVELOPERS NSE 1D" or similar.
    """
    if not top_left_text or not top_left_text.strip():
        return None
    lines = top_left_text.strip().split("\n")
    first_line = (lines[0] if lines else "").strip()
    # Take first line and drop trailing exchange/timeframe-like tokens (NSE, BSE, 1D, 5m, etc.)
    parts = first_line.split()
    symbol_parts = []
    for p in parts:
        if re.match(r"^(NSE|BSE|NFO|MCX|1D|5m|15m|1H)$", p, re.I):
            break
        if re.match(r"^\d+[mHDd]$", p):
            break
        symbol_parts.append(p)
    if symbol_parts:
        return " ".join(symbol_parts).strip()
    return first_line if first_line else None


def parse_price_candidates(right_scale_text: str) -> List[float]:
    """Extract all price-like numbers from right-scale OCR, ordered (top to bottom in typical layout)."""
    if not right_scale_text:
        return []
    candidates = []
    for m in RE_PRICE.finditer(right_scale_text):
        try:
            v = float(m.group(1).replace(",", ""))
            if 0.01 < v < 1e7:  # sane price range
                candidates.append(v)
        except ValueError:
            continue
    return candidates


def infer_direction_from_prices(entry: float, sl: float, target: float) -> Optional[str]:
    """LONG if SL < Entry and Target > Entry; SHORT if SL > Entry and Target < Entry; else UNKNOWN."""
    if sl < entry and target > entry:
        return "LONG"
    if sl > entry and target < entry:
        return "SHORT"
    return "UNKNOWN"


def resolve_entry_sl_target(
    price_candidates: List[float],
    stop_distance: Optional[float],
    target_distance: Optional[float],
) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """
    Given overlay distances and list of prices from right scale, find best (entry, sl, target).
    SHORT: SL = Entry + stop_distance, Target = Entry - target_distance.
    LONG:  SL = Entry - stop_distance, Target = Entry + target_distance.
    """
    tol = 2.0  # price tolerance
    if not price_candidates:
        return None, None, None
    if stop_distance is None and target_distance is None:
        if len(price_candidates) >= 3:
            sorted_p = sorted(price_candidates)
            return sorted_p[1], sorted_p[0], sorted_p[2]
        return None, None, None
    if stop_distance is None:
        stop_distance = 0.0
    if target_distance is None:
        target_distance = 0.0

    best_entry = best_sl = best_target = None
    best_err = float("inf")

    for entry in price_candidates:
        # SHORT: sl = entry + stop_dist, target = entry - target_dist
        sl_short = entry + stop_distance
        t_short = entry - target_distance
        sl_cand = min(price_candidates, key=lambda x: abs(x - sl_short))
        t_cand = min(price_candidates, key=lambda x: abs(x - t_short))
        if abs(sl_cand - sl_short) <= tol and abs(t_cand - t_short) <= tol:
            err = abs(sl_cand - sl_short) + abs(t_cand - t_short)
            if err < best_err:
                best_err = err
                best_entry, best_sl, best_target = entry, sl_cand, t_cand
        # LONG: sl = entry - stop_dist, target = entry + target_dist
        sl_long = entry - stop_distance
        t_long = entry + target_distance
        sl_cand = min(price_candidates, key=lambda x: abs(x - sl_long))
        t_cand = min(price_candidates, key=lambda x: abs(x - t_long))
        if abs(sl_cand - sl_long) <= tol and abs(t_cand - t_long) <= tol:
            err = abs(sl_cand - sl_long) + abs(t_cand - t_long)
            if err < best_err:
                best_err = err
                best_entry, best_sl, best_target = entry, sl_cand, t_cand

    if best_entry is not None:
        return best_entry, best_sl, best_target
    if len(price_candidates) >= 3:
        sorted_p = sorted(price_candidates)
        return sorted_p[1], sorted_p[0], sorted_p[2]
    return None, None, None


def parse_all(ocr_by_region: Dict[str, str]) -> DraftPlanResult:
    """
    Build DraftPlanResult from OCR text by region.
    Does not set confidence; validators/confidence module will.
    """
    result = DraftPlanResult()
    overlay_text = ocr_by_region.get("overlay", "") or ""
    top_left = ocr_by_region.get("top_left", "") or ""
    right_scale = ocr_by_region.get("right_scale", "") or ""

    stop_dist, target_dist, rr_overlay = parse_overlay_metrics(overlay_text)
    result.stop_distance = stop_dist
    result.target_distance = target_dist
    result.rr_from_overlay = rr_overlay
    if stop_dist is not None:
        result.evidence.append(FieldEvidence("stop_distance", f"Stop: {stop_dist}", "overlay"))
    if target_dist is not None:
        result.evidence.append(FieldEvidence("target_distance", f"Target: {target_dist}", "overlay"))
    if rr_overlay is not None:
        result.evidence.append(FieldEvidence("rr", f"Risk/Reward: {rr_overlay}", "overlay"))

    symbol = parse_symbol(top_left)
    if symbol:
        result.symbol = symbol
        result.evidence.append(FieldEvidence("symbol", symbol, "top_left"))

    prices = parse_price_candidates(right_scale)
    entry, sl, target = resolve_entry_sl_target(prices, stop_dist, target_dist)
    result.entry = entry
    result.sl = sl
    result.target = target
    if entry is not None:
        result.evidence.append(FieldEvidence("entry", str(entry), "right_scale"))
    if sl is not None:
        result.evidence.append(FieldEvidence("sl", str(sl), "right_scale"))
    if target is not None:
        result.evidence.append(FieldEvidence("target", str(target), "right_scale"))

    if entry is not None and sl is not None and target is not None:
        result.direction = infer_direction_from_prices(entry, sl, target)
        result.evidence.append(FieldEvidence("direction", result.direction or "", "inferred"))

    if stop_dist and stop_dist != 0 and target_dist is not None:
        result.rr_computed = round(target_dist / stop_dist, 2)

    result.rr = result.rr_from_overlay or result.rr_computed
    return result
