"""
Text-extraction + parsing layer for TradingView-style screenshots.
Optimized for TradingView / Kite / Dhan. Uses OpenCV + pytesseract.
Tesseract must be installed (e.g. brew install tesseract on macOS).
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np
import pytesseract

# Ensure tesseract is findable (e.g. when run from venv without brew in PATH)
def _init_tesseract_cmd() -> None:
    if pytesseract.pytesseract.tesseract_cmd is not None:
        return
    # Prefer PATH, then common Homebrew locations
    tesseract_in_path = shutil.which("tesseract")
    if tesseract_in_path:
        pytesseract.pytesseract.tesseract_cmd = tesseract_in_path
        return
    for candidate in (
        "/opt/homebrew/bin/tesseract",  # Apple Silicon Homebrew
        "/usr/local/bin/tesseract",     # Intel Homebrew
    ):
        if Path(candidate).exists():
            pytesseract.pytesseract.tesseract_cmd = candidate
            return


_init_tesseract_cmd()

# -----------------------------------------------------------------------------
# Region crop percentages (tune for different resolutions)
# Top-left: symbol; Center: overlay (Stop/Target/RR); Right: price scale
# -----------------------------------------------------------------------------
TOP_LEFT_X0, TOP_LEFT_X1 = 0.0, 0.55
TOP_LEFT_Y0, TOP_LEFT_Y1 = 0.0, 0.18

OVERLAY_X0, OVERLAY_X1 = 0.35, 0.75
OVERLAY_Y0, OVERLAY_Y1 = 0.20, 0.65

RIGHT_SCALE_X0, RIGHT_SCALE_X1 = 0.82, 1.0
RIGHT_SCALE_Y0, RIGHT_SCALE_Y1 = 0.0, 0.80

# OCR scale factor (1.5 or 2x improves small text)
OCR_SCALE = 2.0

# -----------------------------------------------------------------------------
# Right-scale tag detection + classification (configurable for calibration)
# -----------------------------------------------------------------------------
TAG_MIN_AREA = 150
TAG_MAX_AREA = 8000
TAG_ASPECT_MIN = 0.15
TAG_ASPECT_MAX = 6.0
TAG_PADDING_PX = 4
TAG_OCR_UPSCALE = 3

# Colored tags (high saturation) - HSV ranges, OpenCV H 0-180, S/V 0-255
HSV_GREEN_TEAL = ((35, 50, 80), (95, 255, 255))
HSV_BLUE_PURPLE = ((100, 50, 80), (145, 255, 255))
HSV_ORANGE = ((5, 80, 80), (25, 255, 255))

# Neutral (black/grey) tag detection - right-most band of strip only
NEUTRAL_STRIP_LEFT_FRAC = 0.35   # use last 65% of strip width (avoid grid)
NEUTRAL_S_MAX = 80               # low saturation = grey/black
NEUTRAL_V_MIN = 25               # exclude very dark clutter
NEUTRAL_V_MAX = 240              # exclude pure white background

# Deterministic classification: Black (SL), Grey (Entry), Light Green (Target)
NEUTRAL_S_THRESHOLD = 80         # below = neutral family (black/grey)
BLACK_V_MAX = 85                 # V_med <= this -> stop_loss_black
GREY_V_MIN = 86                  # V_med in [GREY_V_MIN, GREY_V_MAX] -> entry_grey
GREY_V_MAX = 200
LIGHT_GREEN_H_LO = 35            # hue range for light green (target)
LIGHT_GREEN_H_HI = 90
LIGHT_GREEN_S_MIN = 45           # minimum saturation for colored
LIGHT_GREEN_V_MIN = 100          # minimum brightness for "light" green
SATURATED_S_MIN = 50             # above this use H_med for colored classification

# Text polarity / OCR (white-on-dark vs dark-on-light)
WHITE_V_MIN = 180
WHITE_S_MAX = 120
BLACK_V_MAX_FOR_TEXT = 100       # dark-on-light: text has low V

# Calibration debug: log HSV + class per tag, save color-coded overlay
CALIBRATION_DEBUG = False
IOU_DEDUPE_THRESHOLD = 0.35     # merge overlapping bboxes below this IoU


def load_image(image_path: str | Path) -> Optional["cv2.Mat"]:
    """Load image with OpenCV (BGR). Returns None if missing or unreadable."""
    path = Path(image_path)
    if not path.exists():
        return None
    img = cv2.imread(str(path))
    return img


def crop_region(img: "cv2.Mat", x0: float, x1: float, y0: float, y1: float) -> "cv2.Mat":
    """Crop image by relative coordinates (0..1)."""
    h, w = img.shape[:2]
    xa, xb = int(w * x0), int(w * x1)
    ya, yb = int(h * y0), int(h * y1)
    return img[ya:yb, xa:xb].copy()


def preprocess_for_ocr(img_bgr: "cv2.Mat") -> "cv2.Mat":
    """
    Grayscale, resize for readability, light blur, then threshold.
    Returns single-channel image suitable for tesseract.
    """
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape[:2]
    scaled = cv2.resize(gray, (int(w * OCR_SCALE), int(h * OCR_SCALE)), interpolation=cv2.INTER_CUBIC)
    blurred = cv2.bilateralFilter(scaled, 9, 75, 75)
    thresh = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    return thresh


def ocr_image(img_gray_or_bin: "cv2.Mat") -> str:
    """Run tesseract. Prefer psm 6 (block), fallback to psm 11 (sparse) if empty."""
    config = "--oem 3 --psm 6"
    text = pytesseract.image_to_string(img_gray_or_bin, config=config).strip()
    if not text:
        text = pytesseract.image_to_string(img_gray_or_bin, config="--oem 3 --psm 11").strip()
    return text


def ocr_digits_only(img_bin: "cv2.Mat") -> str:
    """OCR with whitelist 0-9 and . , for price tags."""
    config = "--oem 3 --psm 7 -c tessedit_char_whitelist=0123456789.,"
    return pytesseract.image_to_string(img_bin, config=config).strip()


# -----------------------------------------------------------------------------
# Right-scale: colored tag detection + white-on-colored preprocessing
# -----------------------------------------------------------------------------


def _mask_color(hsv: "cv2.Mat", lower: tuple[int, int, int], upper: tuple[int, int, int]) -> "cv2.Mat":
    return cv2.inRange(hsv, np.array(lower), np.array(upper))


def _iou(box1: tuple[int, int, int, int], box2: tuple[int, int, int, int]) -> float:
    """Intersection over union of two boxes (x, y, w, h)."""
    x1, y1, w1, h1 = box1
    x2, y2, w2, h2 = box2
    xi = max(x1, x2)
    yi = max(y1, y2)
    xi2 = min(x1 + w1, x2 + w2)
    yi2 = min(y1 + h1, y2 + h2)
    if xi2 <= xi or yi2 <= yi:
        return 0.0
    inter = (xi2 - xi) * (yi2 - yi)
    a1 = w1 * h1
    a2 = w2 * h2
    union = a1 + a2 - inter
    return inter / union if union > 0 else 0.0


def _dedupe_bboxes(
    rects: list[tuple[int, int, int, int, Any]],
    iou_threshold: float = IOU_DEDUPE_THRESHOLD,
) -> list[tuple[int, int, int, int, Any]]:
    """Merge overlapping bboxes (keep first, drop later if IoU >= threshold). Extra element (e.g. class) kept from first."""
    if not rects:
        return []
    out: list[tuple[int, int, int, int, Any]] = []
    for r in rects:
        x, y, w, h, extra = r
        box = (x, y, w, h)
        kept = True
        for i, o in enumerate(out):
            if _iou(box, (o[0], o[1], o[2], o[3])) >= iou_threshold:
                kept = False
                break
        if kept:
            out.append(r)
    return out


def _filter_rect(area: float, w: int, h: int) -> bool:
    if area < TAG_MIN_AREA or area > TAG_MAX_AREA:
        return False
    if w < 2 or h < 2:
        return False
    aspect = w / h if h else 0
    if aspect < TAG_ASPECT_MIN or aspect > TAG_ASPECT_MAX:
        return False
    return True


def _classify_tag_color(roi_bgr: "cv2.Mat") -> str:
    """Classify by dominant hue: ltp (green/teal), ema (blue/purple), alert (orange), other (backward compat)."""
    if roi_bgr.size == 0:
        return "other"
    hsv = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2HSV)
    h, s, v = cv2.split(hsv)
    mean_h = int(np.mean(h))
    mean_s = int(np.mean(s))
    if 35 <= mean_h <= 95 and mean_s >= 40:
        return "ltp"
    if 100 <= mean_h <= 145 and mean_s >= 40:
        return "ema"
    if 5 <= mean_h <= 25 and mean_s >= 60:
        return "alert"
    return "other"


def detect_colored_tag_rects(right_scale_bgr: "cv2.Mat") -> list[tuple[int, int, int, int, str]]:
    """Find high-saturation colored rectangles. Returns (x, y, w, h, old_class)."""
    if right_scale_bgr is None or right_scale_bgr.size == 0:
        return []
    hsv = cv2.cvtColor(right_scale_bgr, cv2.COLOR_BGR2HSV)
    mg = _mask_color(hsv, HSV_GREEN_TEAL[0], HSV_GREEN_TEAL[1])
    mb = _mask_color(hsv, HSV_BLUE_PURPLE[0], HSV_BLUE_PURPLE[1])
    mo = _mask_color(hsv, HSV_ORANGE[0], HSV_ORANGE[1])
    combined = cv2.bitwise_or(cv2.bitwise_or(mg, mb), mo)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    combined = cv2.morphologyEx(combined, cv2.MORPH_CLOSE, kernel)
    contours, _ = cv2.findContours(combined, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    result: list[tuple[int, int, int, int, str]] = []
    for c in contours:
        area = cv2.contourArea(c)
        x, y, w, h = cv2.boundingRect(c)
        if not _filter_rect(area, w, h):
            continue
        roi = right_scale_bgr[y : y + h, x : x + w]
        result.append((x, y, w, h, _classify_tag_color(roi)))
    result.sort(key=lambda t: t[1])
    return result


def detect_neutral_tag_rects(right_scale_bgr: "cv2.Mat") -> list[tuple[int, int, int, int]]:
    """
    Find black/grey tag rectangles: low saturation, value in [V_MIN, V_MAX], restricted to
    right-most band (e.g. last 65% of strip). Morph close/open, same area/aspect filters.
    Returns list of (x, y, w, h) in strip coordinates.
    """
    if right_scale_bgr is None or right_scale_bgr.size == 0:
        return []
    rh, rw = right_scale_bgr.shape[:2]
    left = int(rw * NEUTRAL_STRIP_LEFT_FRAC)
    strip = right_scale_bgr[:, left:]  # right-most band
    hsv = cv2.cvtColor(strip, cv2.COLOR_BGR2HSV)
    h, s, v = cv2.split(hsv)
    neutral = (s <= NEUTRAL_S_MAX) & (v >= NEUTRAL_V_MIN) & (v <= NEUTRAL_V_MAX)
    mask = np.where(neutral, 255, 0).astype(np.uint8)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    result: list[tuple[int, int, int, int]] = []
    for c in contours:
        area = cv2.contourArea(c)
        x, y, w, h = cv2.boundingRect(c)
        if not _filter_rect(area, w, h):
            continue
        result.append((x + left, y, w, h))  # back to full strip coords
    result.sort(key=lambda t: t[1])
    return result


def merge_all_tag_rects(
    right_scale_bgr: "cv2.Mat",
) -> list[tuple[int, int, int, int, str]]:
    """Colored + neutral contours, dedupe by IoU. Each item (x, y, w, h, old_class). Neutral gets old_class 'other'."""
    colored = detect_colored_tag_rects(right_scale_bgr)
    neutral = detect_neutral_tag_rects(right_scale_bgr)
    combined: list[tuple[int, int, int, int, str]] = [
        (x, y, w, h, oc) for x, y, w, h, oc in colored
    ]
    for (x, y, w, h) in neutral:
        combined.append((x, y, w, h, "other"))
    combined.sort(key=lambda t: t[1])
    return _dedupe_bboxes(combined)


def classify_tag_deterministic(roi_bgr: "cv2.Mat") -> tuple[str, float, float, float]:
    """
    Classify ROI into stop_loss_black, entry_grey, target_light_green, other using median S, V, H.
    Returns (class_name, s_med, v_med, h_med). H_med only meaningful for saturated pixels.
    """
    if roi_bgr is None or roi_bgr.size == 0:
        return ("other", 0.0, 0.0, 0.0)
    hsv = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2HSV)
    h, s, v = cv2.split(hsv)
    s_med = float(np.median(s))
    v_med = float(np.median(v))
    saturated = s >= SATURATED_S_MIN
    h_med = float(np.median(h[saturated])) if np.any(saturated) else 0.0

    if s_med <= NEUTRAL_S_THRESHOLD:
        if v_med <= BLACK_V_MAX:
            return ("stop_loss_black", s_med, v_med, h_med)
        if GREY_V_MIN <= v_med <= GREY_V_MAX:
            return ("entry_grey", s_med, v_med, h_med)
        return ("other", s_med, v_med, h_med)
    if (
        LIGHT_GREEN_H_LO <= h_med <= LIGHT_GREEN_H_HI
        and s_med >= LIGHT_GREEN_S_MIN
        and v_med >= LIGHT_GREEN_V_MIN
    ):
        return ("target_light_green", s_med, v_med, h_med)
    return ("other", s_med, v_med, h_med)


def detect_text_polarity(roi_bgr: "cv2.Mat") -> str:
    """
    Estimate light-on-dark vs dark-on-light. Returns 'light_on_dark' or 'dark_on_light'.
    Uses median brightness and contrast: try white-ish mask vs black-ish mask, pick the one
    with more compact connected components (digit-like).
    """
    if roi_bgr is None or roi_bgr.size == 0:
        return "light_on_dark"
    hsv = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2HSV)
    _, s, v = cv2.split(hsv)
    med_v = np.median(v)
    white_mask = (v >= WHITE_V_MIN) & (s <= WHITE_S_MAX)
    black_mask = (v <= BLACK_V_MAX_FOR_TEXT)
    n_white = np.count_nonzero(white_mask)
    n_black = np.count_nonzero(black_mask)
    if n_white >= n_black and n_white > 10:
        return "light_on_dark"
    if n_black > 10:
        return "dark_on_light"
    return "light_on_dark" if med_v < 128 else "dark_on_light"


def preprocess_white_text_on_colored(roi_bgr: "cv2.Mat") -> "cv2.Mat":
    """
    Preprocess ROI for white text on colored background: HSV mask for white,
    binarize, upscale. Returns single-channel (black text on white) for OCR.
    """
    if roi_bgr is None or roi_bgr.size == 0:
        return np.zeros((10, 10), dtype=np.uint8)
    hsv = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2HSV)
    _, s, v = cv2.split(hsv)
    white_mask = (v >= WHITE_V_MIN) & (s <= WHITE_S_MAX)
    bin_img = np.where(white_mask, 255, 0).astype(np.uint8)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2))
    bin_img = cv2.morphologyEx(bin_img, cv2.MORPH_CLOSE, kernel)
    h, w = bin_img.shape[:2]
    bin_img = cv2.resize(
        bin_img, (w * TAG_OCR_UPSCALE, h * TAG_OCR_UPSCALE),
        interpolation=cv2.INTER_CUBIC,
    )
    bin_img = 255 - bin_img
    return bin_img


def preprocess_dark_text_on_light(roi_bgr: "cv2.Mat") -> "cv2.Mat":
    """Binarize for dark text on light background: low V = text, then invert to black-on-white."""
    if roi_bgr is None or roi_bgr.size == 0:
        return np.zeros((10, 10), dtype=np.uint8)
    hsv = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2HSV)
    _, _, v = cv2.split(hsv)
    text_mask = v <= BLACK_V_MAX_FOR_TEXT
    bin_img = np.where(text_mask, 255, 0).astype(np.uint8)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2))
    bin_img = cv2.morphologyEx(bin_img, cv2.MORPH_CLOSE, kernel)
    h, w = bin_img.shape[:2]
    bin_img = cv2.resize(
        bin_img, (w * TAG_OCR_UPSCALE, h * TAG_OCR_UPSCALE),
        interpolation=cv2.INTER_CUBIC,
    )
    bin_img = 255 - bin_img
    return bin_img


def preprocess_tag_for_ocr(roi_bgr: "cv2.Mat", polarity: str) -> "cv2.Mat":
    """Choose preprocessing by text polarity; returns black text on white image."""
    if polarity == "dark_on_light":
        return preprocess_dark_text_on_light(roi_bgr)
    return preprocess_white_text_on_colored(roi_bgr)


def parse_one_price(text: str) -> Optional[float]:
    """Extract a single price from OCR string (e.g. '1061.46' or '1,029.65')."""
    if not text:
        return None
    cleaned = re.sub(r"\s+", "", text).replace(",", "")
    m = re.search(r"([0-9]+(?:\.[0-9]+)?)", cleaned)
    if not m:
        return None
    try:
        v = float(m.group(1))
    except ValueError:
        return None
    if v < 1 or v > 200_000:
        return None
    return round(v, 2)


def _distance_to_right_edge(x: int, w: int, strip_width: int) -> float:
    """Distance from bbox center to right edge (smaller = closer to price column)."""
    cx = x + w / 2
    return strip_width - cx


def _save_calibration_overlay(
    right_scale_bgr: "cv2.Mat",
    tag_debug_list: list[dict[str, Any]],
    debug_path: Path,
) -> None:
    """Save combined debug image with bboxes color-coded by class and labels (S_med, V_med, H_med, class)."""
    vis = right_scale_bgr.copy()
    # BGR colors by class
    color_by_class = {
        "stop_loss_black": (255, 0, 0),    # blue
        "entry_grey": (128, 128, 128),     # gray
        "target_light_green": (0, 255, 0), # green
        "other": (0, 255, 255),            # yellow
    }
    for info in tag_debug_list:
        x, y, w, h = info["bbox"]
        cl = info.get("class", "other")
        color = color_by_class.get(cl, (0, 255, 255))
        cv2.rectangle(vis, (x, y), (x + w, y + h), color, 2)
        label = f"{cl} S={info.get('s_med', 0):.0f} V={info.get('v_med', 0):.0f} H={info.get('h_med', 0):.0f}"
        cv2.putText(vis, label, (x, max(y - 2, 10)), cv2.FONT_HERSHEY_SIMPLEX, 0.35, color, 1)
    cv2.imwrite(str(debug_path / "calibration_overlay.png"), vis)


def extract_and_classify_right_scale_tags(
    right_scale_bgr: "cv2.Mat",
    debug_dir: str | Path | None = None,
    calibration_debug: bool = CALIBRATION_DEBUG,
) -> tuple[dict[str, Any], list[float], dict[str, Any], list[dict[str, Any]]]:
    """
    Detect all tags (colored + neutral), classify deterministically, OCR with polarity-aware
    preprocessing. Returns (right_scale_tags, right_scale_price_candidates, explicit_prices, tag_debug_list).
    explicit_prices: { entry_price, stop_loss_price, target_price }.
    tag_debug_list: for calibration, list of { bbox, s_med, v_med, h_med, class, ocr_raw }.
    """
    tags: dict[str, Any] = {"ltp": None, "ema": [], "alert": [], "other": []}
    all_prices: list[float] = []
    explicit: dict[str, Any] = {"entry_price": None, "stop_loss_price": None, "target_price": None}
    tag_debug_list: list[dict[str, Any]] = []

    rects = merge_all_tag_rects(right_scale_bgr)
    rh, rw = right_scale_bgr.shape[:2]

    # Collect candidates per explicit class for tie-break
    sl_candidates: list[tuple[float, int, int, int, int]] = []   # (price, dist_to_right, -area, x, y)
    entry_candidates: list[tuple[float, int, int, int, int]] = []
    target_candidates: list[tuple[float, int, int, int, int]] = []

    for i, (x, y, w, h, old_class) in enumerate(rects):
        x1 = max(0, x - TAG_PADDING_PX)
        y1 = max(0, y - TAG_PADDING_PX)
        x2 = min(rw, x + w + TAG_PADDING_PX)
        y2 = min(rh, y + h + TAG_PADDING_PX)
        roi = right_scale_bgr[y1:y2, x1:x2]
        det_class, s_med, v_med, h_med = classify_tag_deterministic(roi)
        polarity = detect_text_polarity(roi)
        preprocessed = preprocess_tag_for_ocr(roi, polarity)
        try:
            ocr_raw = ocr_digits_only(preprocessed)
        except Exception:
            ocr_raw = ""
        price = parse_one_price(ocr_raw)

        tag_debug_list.append({
            "bbox": (x, y, w, h),
            "s_med": s_med, "v_med": v_med, "h_med": h_med,
            "class": det_class,
            "ocr_raw": ocr_raw,
        })

        if price is not None:
            all_prices.append(price)
            dist = _distance_to_right_edge(x, w, rw)
            area = w * h
            t = (price, int(dist), -area, x, y)
            if det_class == "stop_loss_black":
                sl_candidates.append(t)
            elif det_class == "entry_grey":
                entry_candidates.append(t)
            elif det_class == "target_light_green":
                target_candidates.append(t)
            if old_class == "ltp":
                tags["ltp"] = price
            elif old_class == "ema":
                tags["ema"].append(price)
            elif old_class == "alert":
                tags["alert"].append(price)
            else:
                tags["other"].append(price)

        if debug_dir:
            debug_path = Path(debug_dir)
            debug_path.mkdir(parents=True, exist_ok=True)
            label = f"{det_class}"
            cv2.imwrite(str(debug_path / f"tag_{i}_{label}_raw.png"), roi)
            cv2.imwrite(str(debug_path / f"tag_{i}_{label}_bin.png"), preprocessed)
            with open(debug_path / f"tag_{i}_{label}_ocr.txt", "w") as f:
                f.write(ocr_raw or "(empty)\n")

    # Tie-break: prefer closest to right edge, then largest area
    def pick_one(candidates: list) -> Optional[float]:
        if not candidates:
            return None
        candidates.sort(key=lambda t: (t[1], t[2]))  # dist ascending, then -area ascending -> larger area first
        return candidates[0][0]

    explicit["stop_loss_price"] = pick_one(sl_candidates)
    explicit["entry_price"] = pick_one(entry_candidates)
    explicit["target_price"] = pick_one(target_candidates)

    if debug_dir:
        dpath = Path(debug_dir)
        if tag_debug_list:
            _save_calibration_overlay(right_scale_bgr, tag_debug_list, dpath)
        if calibration_debug and tag_debug_list:
            log_data = [
                {
                    "bbox": list(info["bbox"]),
                    "s_med": info.get("s_med"), "v_med": info.get("v_med"), "h_med": info.get("h_med"),
                    "class": info.get("class"), "ocr_raw": info.get("ocr_raw", ""),
                }
                for info in tag_debug_list
            ]
            with open(dpath / "calibration_log.json", "w") as f:
                json.dump(log_data, f, indent=2)

    seen: set[float] = set()
    candidates: list[float] = []
    for p in sorted(all_prices):
        if p not in seen:
            seen.add(p)
            candidates.append(p)
    return tags, candidates, explicit, tag_debug_list


# -----------------------------------------------------------------------------
# Parsing (symbol, overlay)
# -----------------------------------------------------------------------------

# Tokens that suggest a line is not the symbol (timeframe / exchange / OHLC)
SYMBOL_NOISE = re.compile(
    r"\b(1D|5D|1W|1M|H1|H4|M15|M5|NSE|BSE|O\b|H\b|L\b|C\b|\d{1,2}:\d{2})\b",
    re.IGNORECASE,
)


def parse_symbol(text_top_left: str) -> Optional[str]:
    """
    First line that looks like a symbol: mostly letters/spaces, length > 3,
    and not full of timeframe/exchange tokens.
    """
    if not text_top_left or not text_top_left.strip():
        return None
    lines = [ln.strip() for ln in text_top_left.splitlines() if ln.strip()]
    for line in lines:
        if len(line) <= 3:
            continue
        if SYMBOL_NOISE.search(line):
            continue
        # Prefer lines that are mostly letters/spaces
        alpha = sum(1 for c in line if c.isalpha() or c.isspace())
        if alpha >= len(line) * 0.6:
            return line.upper().strip()
    # Fallback: first long enough line
    for line in lines:
        if len(line) > 3:
            return line.upper().strip()
    return None


def parse_overlay_metrics(text_overlay: str) -> tuple[Optional[float], Optional[float], Optional[float]]:
    """
    Extract stop_distance, target_distance, rr_ratio from overlay text.
    Returns (stop, target, rr).
    """
    stop = target = rr = None

    # Stop: "Stop: 25.85" or "Stop 25.85"
    m = re.search(r"Stop[:\s]+([0-9]+(?:\.[0-9]+)?)", text_overlay, re.IGNORECASE)
    if m:
        try:
            stop = float(m.group(1))
        except ValueError:
            pass

    # Target: "Target: 153.75" or "Target 153.75"
    m = re.search(r"Target[:\s]+([0-9]+(?:\.[0-9]+)?)", text_overlay, re.IGNORECASE)
    if m:
        try:
            target = float(m.group(1))
        except ValueError:
            pass

    # Risk/Reward: "Risk/Reward Ratio: 5.95" or "Risk/Reward: 5.95" or "Risk Reward 5.95"
    patterns = [
        r"Risk\s*/\s*Reward(?:\s+Ratio)?[:\s]+([0-9]+(?:\.[0-9]+)?)",
        r"Risk\s*Reward(?:\s+Ratio)?[:\s]+([0-9]+(?:\.[0-9]+)?)",
        r"Risk/Reward[:\s]+([0-9]+(?:\.[0-9]+)?)",
    ]
    for pat in patterns:
        m = re.search(pat, text_overlay, re.IGNORECASE)
        if m:
            try:
                rr = float(m.group(1))
                break
            except ValueError:
                pass

    return (stop, target, rr)


# Price-like: digits with optional thousands comma and decimal
PRICE_RE = re.compile(r"([0-9]{1,3}(?:,[0-9]{3})*(?:\.[0-9]+)?)")


def parse_right_scale_prices(text_right_scale: str) -> list[float]:
    """
    Extract price-like floats from right-scale OCR text.
    Filter out volume (e.g. 1.796M), percentages; keep plausible prices 1..200000.
    Deduplicate by rounding to 2 decimals.
    """
    candidates: list[float] = []
    for m in PRICE_RE.finditer(text_right_scale):
        raw = m.group(1).replace(",", "")
        try:
            v = float(raw)
        except ValueError:
            continue
        # Skip volume-style (e.g. 1.796M would already be parsed as 1.796; skip very small)
        if v < 1:
            continue
        if v > 200_000:
            continue
        # Reject if surrounded by % or M/K (heuristic: skip if line has % or M/K)
        start, end = m.start(), m.end()
        snippet = text_right_scale[max(0, start - 2) : end + 3]
        if "%" in snippet or re.search(r"[MK]\s*$", snippet, re.IGNORECASE):
            continue
        candidates.append(round(v, 2))
    # Deduplicate by value
    seen: set[float] = set()
    out: list[float] = []
    for v in candidates:
        if v not in seen:
            seen.add(v)
            out.append(v)
    return sorted(out)


# -----------------------------------------------------------------------------
# Main API
# -----------------------------------------------------------------------------


def extract_plan_text_fields(
    image_path: str | Path,
    debug_dir: str | None = None,
    calibration_debug: bool | None = None,
) -> dict:
    """
    Load image, crop regions, run OCR, parse symbol/overlay/right-scale.
    Returns dict with symbol_name, stop_distance_points, target_distance_points,
    rr_ratio, entry_price, stop_loss_price, target_price, right_scale_price_candidates,
    right_scale_tags, raw_text.
    If debug_dir is set, saves cropped and preprocessed images plus calibration_overlay.png.
    calibration_debug: if True, log per-tag HSV + class to calibration_log.json (uses CALIBRATION_DEBUG when None).
    """
    img = load_image(image_path)
    if img is None:
        return _empty_result("image not found or unreadable")

    h, w = img.shape[:2]
    raw_text: dict[str, str] = {}

    # Crops (relative)
    top_left = crop_region(img, TOP_LEFT_X0, TOP_LEFT_X1, TOP_LEFT_Y0, TOP_LEFT_Y1)
    overlay = crop_region(img, OVERLAY_X0, OVERLAY_X1, OVERLAY_Y0, OVERLAY_Y1)
    right_scale = crop_region(img, RIGHT_SCALE_X0, RIGHT_SCALE_X1, RIGHT_SCALE_Y0, RIGHT_SCALE_Y1)

    if debug_dir:
        Path(debug_dir).mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(Path(debug_dir) / "debug_top_left_raw.png"), top_left)
        cv2.imwrite(str(Path(debug_dir) / "debug_overlay_raw.png"), overlay)
        cv2.imwrite(str(Path(debug_dir) / "debug_right_scale_raw.png"), right_scale)

    # Preprocess for OCR
    top_left_bin = preprocess_for_ocr(top_left)
    overlay_bin = preprocess_for_ocr(overlay)
    right_scale_bin = preprocess_for_ocr(right_scale)

    if debug_dir:
        cv2.imwrite(str(Path(debug_dir) / "debug_top_left_bin.png"), top_left_bin)
        cv2.imwrite(str(Path(debug_dir) / "debug_overlay_bin.png"), overlay_bin)
        cv2.imwrite(str(Path(debug_dir) / "debug_right_scale_bin.png"), right_scale_bin)

    # OCR for top-left and overlay
    try:
        raw_text["top_left"] = ocr_image(top_left_bin)
        raw_text["overlay"] = ocr_image(overlay_bin)
    except pytesseract.TesseractNotFoundError:
        raise RuntimeError(
            "Tesseract OCR is not installed or not in PATH. "
            "Install it with: brew install tesseract"
        ) from None

    # Right scale: colored + neutral tag detection, deterministic classify, polarity-aware OCR
    entry_price = stop_loss_price = target_price = None
    cal = calibration_debug if calibration_debug is not None else CALIBRATION_DEBUG
    try:
        right_scale_tags, right_scale_price_candidates, explicit_prices, _ = extract_and_classify_right_scale_tags(
            right_scale, debug_dir=debug_dir, calibration_debug=cal
        )
        entry_price = explicit_prices.get("entry_price")
        stop_loss_price = explicit_prices.get("stop_loss_price")
        target_price = explicit_prices.get("target_price")
        if not right_scale_price_candidates:
            # Fallback: full-region OCR when no tags found
            right_scale_bin = preprocess_for_ocr(right_scale)
            raw_text["right_scale"] = ocr_image(right_scale_bin)
            right_scale_price_candidates = parse_right_scale_prices(raw_text["right_scale"])
        else:
            raw_text["right_scale"] = "(tag-based extraction)"
    except pytesseract.TesseractNotFoundError:
        raise RuntimeError(
            "Tesseract OCR is not installed or not in PATH. "
            "Install it with: brew install tesseract"
        ) from None

    # Parse symbol and overlay
    symbol_name = parse_symbol(raw_text["top_left"])
    stop_dist, target_dist, rr = parse_overlay_metrics(raw_text["overlay"])

    return {
        "symbol_name": symbol_name,
        "stop_distance_points": stop_dist,
        "target_distance_points": target_dist,
        "rr_ratio": rr,
        "entry_price": entry_price,
        "stop_loss_price": stop_loss_price,
        "target_price": target_price,
        "right_scale_price_candidates": right_scale_price_candidates,
        "right_scale_tags": right_scale_tags,
        "raw_text": raw_text,
    }


def _empty_result(reason: str = "") -> dict:
    """Return result dict with no extracted data."""
    return {
        "symbol_name": None,
        "stop_distance_points": None,
        "target_distance_points": None,
        "rr_ratio": None,
        "entry_price": None,
        "stop_loss_price": None,
        "target_price": None,
        "right_scale_price_candidates": [],
        "right_scale_tags": {"ltp": None, "ema": [], "alert": [], "other": []},
        "raw_text": {"top_left": "", "overlay": "", "right_scale": ""},
    }
