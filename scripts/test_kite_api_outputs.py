#!/usr/bin/env python3
"""
Ad-hoc script to inspect raw Kite API responses.

Calls every Kite API used in the risk dashboard and prints:
  - Response type and structure
  - Top-level keys/length
  - Full raw output (JSON) and any metadata

Usage (from repo root, with Kite token configured):
  python scripts/test_kite_api_outputs.py
  python scripts/test_kite_api_outputs.py --no-ltp    # skip LTP (no instruments needed)
  python scripts/test_kite_api_outputs.py --compact   # shorter output
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

repo_root = Path(__file__).resolve().parent.parent
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))


def _describe(obj, compact: bool = False) -> str:
    """Describe structure: type, keys/length, sample."""
    t = type(obj).__name__
    if obj is None:
        return f"None (type: {t})"
    if isinstance(obj, dict):
        keys = list(obj.keys())
        if compact:
            return f"dict, keys={keys[:10]}{'...' if len(keys) > 10 else ''}"
        return f"dict, keys={keys}"
    if isinstance(obj, list):
        n = len(obj)
        if compact and n > 3:
            return f"list, len={n}, first_item_keys={list(obj[0].keys()) if obj and isinstance(obj[0], dict) else type(obj[0])}"
        if obj and isinstance(obj[0], dict):
            return f"list, len={n}, first_item_keys={list(obj[0].keys())}"
        return f"list, len={n}"
    return f"{t}"


def _to_json_safe(obj):
    """Convert to JSON-serializable form for printing."""
    if obj is None:
        return None
    if isinstance(obj, dict):
        return {k: _to_json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_to_json_safe(v) for v in obj]
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    if isinstance(obj, (str, int, float, bool)):
        return obj
    return str(obj)


def _print_section(title: str, data: object, compact: bool = False) -> None:
    print("\n" + "=" * 70)
    print(f"  {title}")
    print("=" * 70)
    print(f"  Type: {type(data).__name__}")
    print(f"  Structure: {_describe(data, compact=compact)}")
    try:
        safe = _to_json_safe(data)
        if compact and isinstance(safe, (list, dict)):
            if isinstance(safe, list) and len(safe) > 5:
                safe = safe[:5] + [f"... ({len(data)} total items)"]
            elif isinstance(safe, dict) and len(safe) > 8:
                safe = dict(list(safe.items())[:8])
                safe["_truncated"] = True
        j = json.dumps(safe, indent=2, default=str)
        if len(j) > 8000 and compact:
            j = j[:8000] + "\n... (truncated)"
        print("  Raw output (JSON-serializable):")
        for line in j.splitlines():
            print(f"    {line}")
    except Exception as e:
        print(f"  (Could not JSON-serialize: {e})")
        print(f"  repr: {repr(data)[:500]}")


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="Inspect raw Kite API responses")
    parser.add_argument("--no-ltp", action="store_true", help="Skip kite.ltp() (needs instrument list)")
    parser.add_argument("--compact", action="store_true", help="Shorter output")
    args = parser.parse_args()

    print("Kite API Output Test")
    print("Authenticating...")

    try:
        from risk_dashboard.kite_auth import ensure_kite
        kite = ensure_kite()
    except Exception as e:
        print(f"Failed to get Kite client: {e}")
        sys.exit(1)

    # Metadata: what the kite object looks like (no secrets)
    print("\n[Metadata] Kite client attributes (non-sensitive):")
    attrs = [a for a in dir(kite) if not a.startswith("_")]
    api_methods = [a for a in attrs if callable(getattr(kite, a, None))]
    print(f"  Callable methods: {api_methods}")

    # 1) profile
    try:
        profile = kite.profile()
        _print_section("kite.profile()", profile, compact=args.compact)
    except Exception as e:
        print("\n" + "=" * 70)
        print("  kite.profile()")
        print("=" * 70)
        print(f"  ERROR: {e}")

    # 2) margins
    for segment in ("equity", "commodity"):
        try:
            margins = kite.margins(segment)
            _print_section(f"kite.margins(segment='{segment}')", margins, compact=args.compact)
        except Exception as e:
            print("\n" + "=" * 70)
            print(f"  kite.margins(segment='{segment}')")
            print("=" * 70)
            print(f"  ERROR: {e}")

    # 3) positions
    try:
        positions = kite.positions()
        _print_section("kite.positions()", positions, compact=args.compact)
    except Exception as e:
        print("\n" + "=" * 70)
        print("  kite.positions()")
        print("=" * 70)
        print(f"  ERROR: {e}")

    # 4) holdings
    try:
        holdings = kite.holdings()
        _print_section("kite.holdings()", holdings, compact=args.compact)
    except Exception as e:
        print("\n" + "=" * 70)
        print("  kite.holdings()")
        print("=" * 70)
        print(f"  ERROR: {e}")

    # 5) orders
    try:
        orders = kite.orders()
        _print_section("kite.orders()", orders, compact=args.compact)
    except Exception as e:
        print("\n" + "=" * 70)
        print("  kite.orders()")
        print("=" * 70)
        print(f"  ERROR: {e}")

    # 6) ltp (needs instruments)
    if not args.no_ltp:
        instruments = ["NSE:NIFTY 50", "NSE:NIFTY BANK"]
        try:
            ltp = kite.ltp(instruments)
            _print_section(f"kite.ltp(instruments={instruments})", ltp, compact=args.compact)
        except Exception as e:
            print("\n" + "=" * 70)
            print(f"  kite.ltp(instruments={instruments})")
            print("=" * 70)
            print(f"  ERROR: {e}")

    # 7) get_gtts (GTT orders)
    try:
        gtts = kite.get_gtts()
        _print_section("kite.get_gtts()", gtts, compact=args.compact)
    except Exception as e:
        print("\n" + "=" * 70)
        print("  kite.get_gtts()")
        print("=" * 70)
        print(f"  ERROR: {e}")

    # 8) trades (today's trades - fill-level; some apps use this)
    try:
        trades = kite.trades()
        _print_section("kite.trades()", trades, compact=args.compact)
    except Exception as e:
        print("\n" + "=" * 70)
        print("  kite.trades()")
        print("=" * 70)
        print(f"  ERROR: {e}")

    print("\n" + "=" * 70)
    print("  Done")
    print("=" * 70)


if __name__ == "__main__":
    main()
