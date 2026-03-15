"""
Preprocess screenshot for OCR: grayscale, contrast, crops for TradingView regions.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

try:
    from PIL import Image, ImageEnhance
    HAS_PIL = True
except ImportError:
    HAS_PIL = False
    Image = None
    ImageEnhance = None


def load_image(image_path: str | Path) -> Optional["Image.Image"]:
    """Load image from path. Returns None if PIL unavailable or file missing."""
    if not HAS_PIL:
        return None
    path = Path(image_path)
    if not path.exists():
        return None
    try:
        return Image.open(path).convert("RGB")
    except Exception as e:
        logger.warning("preprocess: could not load image %s: %s", path, e)
        return None


def preprocess_for_ocr(img: "Image.Image") -> "Image.Image":
    """Grayscale and contrast for better OCR. No numpy required."""
    if not HAS_PIL:
        return img
    try:
        gray = img.convert("L")
        if ImageEnhance:
            enhancer = ImageEnhance.Contrast(gray)
            gray = enhancer.enhance(1.5)
        return gray
    except Exception as e:
        logger.warning("preprocess: ocr prep failed: %s", e)
        return img.convert("L") if img.mode != "L" else img


def crop_region(img: "Image.Image", region: str, width: int, height: int) -> "Image.Image":
    """
    Crop to TradingView-style regions (fractions of width/height).
    region: "top_left" | "right_scale" | "overlay"
    """
    w, h = img.size
    if region == "top_left":
        # Symbol typically top-left, ~30% width, ~15% height
        return img.crop((0, 0, int(w * 0.35), int(h * 0.15)))
    if region == "right_scale":
        # Price scale on right, ~15% width, full height
        return img.crop((int(w * 0.85), 0, w, h))
    if region == "overlay":
        # Position tool overlay: middle 50% x, 30–70% y
        return img.crop((int(w * 0.25), int(h * 0.3), int(w * 0.75), int(h * 0.7)))
    return img


def get_regions(image_path: str | Path) -> dict:
    """
    Load image and return dict of region name -> preprocessed PIL Image for OCR.
    Returns {} if load fails or PIL unavailable.
    """
    img = load_image(image_path)
    if img is None:
        return {}
    w, h = img.size
    preprocessed = preprocess_for_ocr(img)
    return {
        "top_left": preprocess_for_ocr(crop_region(img, "top_left", w, h)),
        "right_scale": preprocess_for_ocr(crop_region(img, "right_scale", w, h)),
        "overlay": preprocess_for_ocr(crop_region(img, "overlay", w, h)),
    }
