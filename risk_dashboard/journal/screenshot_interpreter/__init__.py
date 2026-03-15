"""
Screenshot interpreter for TradingView-style charts.
Public API: interpret_plan_from_screenshot(image_path) -> DraftPlanResult
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Callable, Optional, Union

from .types import DraftPlanResult
from .preprocess import get_regions
from .ocr_engine import run_ocr_on_regions
from .tv_parser import parse_all
from .confidence import score_overall_confidence


def interpret_plan_from_screenshot(
    image_path: Union[str, Path],
    progress_callback: Optional[Callable[[float, str], None]] = None,
) -> DraftPlanResult:
    """
    Process a chart screenshot and extract plan fields (symbol, entry, sl, target, rr, direction).
    progress_callback(progress_0_to_1, message) is called at each stage for UI progress bars.
    Returns DraftPlanResult with confidence and evidence. Does not persist anything.
    """
    def report(p: float, msg: str) -> None:
        if progress_callback:
            progress_callback(p, msg)

    path = Path(image_path)
    if not path.exists():
        return DraftPlanResult()
    report(0.05, "Loading image…")
    regions = get_regions(path)
    if not regions:
        return DraftPlanResult()
    report(0.2, "Running OCR on chart regions…")
    ocr_text = run_ocr_on_regions(regions)
    report(0.5, "Extracting prices and overlay text…")
    result = parse_all(ocr_text)
    report(0.8, "Validating and scoring confidence…")
    score_overall_confidence(result)
    report(1.0, "Done")
    return result


def interpret_plan_from_image_bytes(
    image_bytes: bytes,
    suffix: str = ".png",
    progress_callback: Optional[Callable[[float, str], None]] = None,
) -> DraftPlanResult:
    """
    Same as interpret_plan_from_screenshot but accepts raw bytes (e.g. from Streamlit upload).
    Writes to a temp file and runs interpreter. Supports progress_callback for UI.
    """
    def report(p: float, msg: str) -> None:
        if progress_callback:
            progress_callback(p, msg)

    report(0.0, "Preparing image…")
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
        f.write(image_bytes)
        path = f.name
    try:
        return interpret_plan_from_screenshot(path, progress_callback=progress_callback)
    finally:
        Path(path).unlink(missing_ok=True)


__all__ = [
    "DraftPlanResult",
    "interpret_plan_from_screenshot",
    "interpret_plan_from_image_bytes",
]
