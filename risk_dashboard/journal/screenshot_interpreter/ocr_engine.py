"""
OCR on preprocessed image regions. Uses Tesseract when available.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, List, Optional, Union

logger = logging.getLogger(__name__)

try:
    import pytesseract
    HAS_TESSERACT = True
except ImportError:
    HAS_TESSERACT = False
    pytesseract = None

try:
    from PIL import Image
    HAS_PIL = True
except ImportError:
    HAS_PIL = False
    Image = None


def run_ocr_on_image(image: Union["Image.Image", str, Path]) -> str:
    """
    Run Tesseract OCR on a single image (PIL Image or path). Returns raw text.
    Returns empty string if OCR unavailable or fails.
    """
    if not HAS_TESSERACT or not HAS_PIL:
        return ""
    try:
        if isinstance(image, (str, Path)):
            image = Image.open(image).convert("RGB")
        return pytesseract.image_to_string(image, config="--psm 6").strip()
    except Exception as e:
        logger.warning("ocr_engine: tesseract failed: %s", e)
        return ""


def run_ocr_on_regions(regions: Dict[str, "Image.Image"]) -> Dict[str, str]:
    """Run OCR on each region; return region name -> text."""
    out = {}
    for name, img in regions.items():
        out[name] = run_ocr_on_image(img)
    return out
