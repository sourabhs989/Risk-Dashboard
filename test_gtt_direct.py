#!/usr/bin/env python3
"""
Direct test script to fetch and display GTT orders from Kite API.
This will show us exactly what the API returns.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from risk_dashboard.kite_auth import ensure_kite
import json

print("=" * 60)
print("Testing GTT API directly")
print("=" * 60)

try:
    kite = ensure_kite()
    print(f"✅ Kite object created: {type(kite)}")
    print(f"✅ Has 'gtt' method: {hasattr(kite, 'gtt')}")
    print(f"✅ Has 'get_gtts' method: {hasattr(kite, 'get_gtts')}")
    print(f"✅ Has 'get_gtt' method: {hasattr(kite, 'get_gtt')}")
    
    # List all methods with 'gtt' in the name
    gtt_methods = [m for m in dir(kite) if 'gtt' in m.lower()]
    print(f"✅ All methods with 'gtt': {gtt_methods}")
    
    print("\n" + "=" * 60)
    print("Calling kite.gtt()...")
    print("=" * 60)
    
    gtt_raw = kite.gtt()
    
    print(f"\n📋 Response type: {type(gtt_raw)}")
    print(f"📋 Is list: {isinstance(gtt_raw, list)}")
    print(f"📋 Is dict: {isinstance(gtt_raw, dict)}")
    
    if isinstance(gtt_raw, list):
        print(f"📋 List length: {len(gtt_raw)}")
        if len(gtt_raw) > 0:
            print(f"\n📋 First item type: {type(gtt_raw[0])}")
            print(f"\n📋 First item (full):")
            print(json.dumps(gtt_raw[0], indent=2, default=str))
    elif isinstance(gtt_raw, dict):
        print(f"📋 Dict keys: {list(gtt_raw.keys())}")
        print(f"\n📋 Full dict structure:")
        print(json.dumps(gtt_raw, indent=2, default=str))
    else:
        print(f"📋 Response value: {gtt_raw}")
        print(f"📋 Response str: {str(gtt_raw)}")
    
    print("\n" + "=" * 60)
    print("Testing get_gtt_orders() function...")
    print("=" * 60)
    
    from risk_dashboard.broker.kite_client import get_gtt_orders
    gtt_orders = get_gtt_orders(kite)
    
    print(f"\n📋 get_gtt_orders() returned: {type(gtt_orders)}")
    print(f"📋 Is list: {isinstance(gtt_orders, list)}")
    if isinstance(gtt_orders, list):
        print(f"📋 List length: {len(gtt_orders)}")
        if len(gtt_orders) > 0:
            print(f"\n📋 First processed GTT order:")
            print(json.dumps(gtt_orders[0], indent=2, default=str))
    
except Exception as e:
    print(f"\n❌ ERROR: {type(e).__name__}: {str(e)}")
    import traceback
    traceback.print_exc()
