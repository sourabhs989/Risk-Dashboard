#!/usr/bin/env python3
"""
Debug script for screenshot text extraction.
Usage: python scripts/debug_screenshot_extract.py "/path/to/screenshot.png"

Calls extract_plan_text_fields(image_path, debug_dir="data/debug_ocr"),
prints extracted fields as pretty JSON, raw OCR text blocks, and candidate counts.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Allow running from repo root
repo_root = Path(__file__).resolve().parent.parent
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

from risk_dashboard.journal.screenshot_interpreter.text_extract import extract_plan_text_fields


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract plan text fields from a TradingView-style screenshot.")
    parser.add_argument("image_path", type=str, help="Path to screenshot image (PNG, JPG, etc.)")
    parser.add_argument(
        "--debug-dir",
        type=str,
        default="data/debug_ocr",
        help="Directory to save debug crops/preprocessed images (default: data/debug_ocr)",
    )
    parser.add_argument(
        "--calibration",
        action="store_true",
        help="Enable calibration mode: log HSV + class per tag to calibration_log.json",
    )
    args = parser.parse_args()

    path = Path(args.image_path)
    if not path.exists():
        print(f"Error: file not found: {path}", file=sys.stderr)
        sys.exit(1)

    result = extract_plan_text_fields(
        str(path), debug_dir=args.debug_dir, calibration_debug=args.calibration
    )

    # Pretty JSON (extracted fields + explicit prices + right_scale_tags)
    print("=== Extracted fields (JSON) ===")
    out = {
        "symbol_name": result["symbol_name"],
        "stop_distance_points": result["stop_distance_points"],
        "target_distance_points": result["target_distance_points"],
        "rr_ratio": result["rr_ratio"],
        "entry_price": result.get("entry_price"),
        "stop_loss_price": result.get("stop_loss_price"),
        "target_price": result.get("target_price"),
        "right_scale_price_candidates": result["right_scale_price_candidates"],
        "right_scale_tags": result.get("right_scale_tags", {}),
    }
    print(json.dumps(out, indent=2))

    print("\n=== Explicit prices (SL / Entry / Target) ===")
    print(f"  entry_price:      {result.get('entry_price')}")
    print(f"  stop_loss_price: {result.get('stop_loss_price')}")
    print(f"  target_price:    {result.get('target_price')}")

    print("\n=== Right-scale tags (backward compat) ===")
    tags = result.get("right_scale_tags", {})
    print(f"  ltp:   {tags.get('ltp')}")
    print(f"  ema:   {tags.get('ema', [])}")
    print(f"  alert: {tags.get('alert', [])}")
    print(f"  other: {tags.get('other', [])}")

    print("\n=== Raw OCR text (by region) ===")
    for region, text in result["raw_text"].items():
        print(f"\n--- {region} ---")
        print(text if text else "(empty)")

    print("\n=== Counts ===")
    n = len(result["right_scale_price_candidates"])
    print(f"right_scale_price_candidates: {n}")

    if args.debug_dir:
        msg = f"\nDebug images saved to: {args.debug_dir} (tag_*_raw.png, tag_*_bin.png, tag_*_ocr.txt, calibration_overlay.png)"
        if args.calibration:
            msg += " + calibration_log.json"
        print(msg)


if __name__ == "__main__":
    main()
