# Risk Tagging Logic - Detailed Explanation

## Overview
The risk tagging logic is located in `risk_dashboard/risk/open_exposure.py` in the `match_position_to_protection()` function (lines 499-529). The debug code in the notebook **does NOT contain the actual logic** - it only displays what the business logic function returns.

## Step-by-Step Logic

### Step 1: Calculate Per-Unit Risk

**For LONG positions:**
```python
per_unit_risk = entry_price - stop_trigger
```
- **Expected behavior**: Stop should be BELOW entry price
  - Example: Entry = ₹100, Stop = ₹95 → per_unit_risk = ₹5 ✅ (positive, correct)
- **Problem case**: Stop is ABOVE entry price
  - Example: Entry = ₹100, Stop = ₹105 → per_unit_risk = -₹5 ❌ (negative, wrong direction)

**For SHORT positions:**
```python
per_unit_risk = stop_trigger - entry_price
```
- **Expected behavior**: Stop should be ABOVE entry price
  - Example: Entry = ₹100, Stop = ₹105 → per_unit_risk = ₹5 ✅ (positive, correct)
- **Problem case**: Stop is BELOW entry price
  - Example: Entry = ₹100, Stop = ₹95 → per_unit_risk = -₹5 ❌ (negative, wrong direction)

### Step 2: Check if Risk is Negative

```python
if per_unit_risk < 0:
```

If `per_unit_risk < 0`, it means the stop is in the **wrong direction** relative to the entry:
- **LONG**: Stop is above entry (should be below)
- **SHORT**: Stop is below entry (should be above)

### Step 3: Calculate Risk as Percentage of Entry

```python
risk_pct_of_entry = abs(per_unit_risk) / entry_price_float * 100
```

This calculates how far the stop is from entry as a percentage:
- Example: Entry = ₹2377.50, Stop = ₹2350.00, per_unit_risk = -₹27.50
- `risk_pct_of_entry = 27.50 / 2377.50 * 100 = 1.16%`

### Step 4: Tag Based on Distance from Entry

```python
if risk_pct_of_entry < 0.5:  # Within 0.5% of entry
    flags.append("risk_zero_trailing")  # Likely trailing SL that moved into profit
else:
    flags.append("suspicious_stop")  # Stop direction seems inconsistent
```

**"risk_zero_trailing" tag:**
- Applied when: `per_unit_risk < 0` AND `risk_pct_of_entry < 0.5%`
- **Assumption**: Stop is very close to entry (within 0.5%), suggesting a trailing stop-loss that moved slightly into profit
- **Example**: Entry = ₹100, Stop = ₹100.40 → per_unit_risk = -₹0.40, risk_pct = 0.4% → Tagged as "risk_zero_trailing"

**"suspicious_stop" tag:**
- Applied when: `per_unit_risk < 0` AND `risk_pct_of_entry >= 0.5%`
- **Assumption**: Stop is far from entry in wrong direction, suggesting wrong stop selected or mismatched
- **Example**: Entry = ₹2377.50, Stop = ₹2350.00 → per_unit_risk = -₹27.50, risk_pct = 1.16% → Tagged as "suspicious_stop"

## The Problem

### Issue 1: GTT Two-Leg Trigger Selection

In `normalize_gtt_order()` (lines 313-332), for two-leg GTT orders, the code selects the trigger based on `transaction_type`:

```python
if transaction_type == "SELL":
    trigger_price = min(trigger_0, trigger_1)  # LONG: choose lower trigger
else:  # BUY
    trigger_price = max(trigger_0, trigger_1)   # SHORT: choose higher trigger
```

**Problem**: This logic assumes:
- For SELL orders (LONG positions): Lower trigger = Stop Loss
- For BUY orders (SHORT positions): Higher trigger = Stop Loss

**But this might be wrong if:**
1. The GTT is set up with triggers in a different order
2. The two triggers are for different purposes (one might be target, one might be SL)
3. The entry price is not between the two triggers

### Issue 2: No Validation Against Entry Price

The GTT normalization happens **before** we know the entry price. So we can't validate that the selected trigger makes sense relative to the entry price at normalization time.

**Example of the bug:**
- SHORT position, Entry = ₹2377.50
- GTT has two triggers: [₹2400, ₹2350]
- Code selects: `max(2400, 2350) = ₹2400` ✅ (correct for SHORT)
- But if triggers are [₹2350, ₹2400] and code selects max = ₹2400, that's still correct

**But what if:**
- GTT has triggers: [₹2350, ₹2400]
- Code incorrectly selects min instead of max → ₹2350 (wrong!)
- Entry = ₹2377.50, Stop = ₹2350 → per_unit_risk = -₹27.50 (negative)
- This gets tagged as "suspicious_stop" (since 1.16% > 0.5%)

### Issue 3: The Logic Doesn't Account for Actual Risk

If a position has **actual risk** (stop is in correct direction), `per_unit_risk` should be **positive**. If it's being tagged as "risk_zero_trailing", it means:
1. The stop trigger was selected incorrectly (wrong trigger from GTT)
2. OR the entry price is wrong/stale
3. OR there's a bug in the trigger selection logic

## Updated Logic (After Fix)

The logic now uses **current market price** to validate trailing SL vs suspicious stop:

### For Negative Risk (per_unit_risk < 0):

**If current price is available:**
- **LONG position**: 
  - If `current_price > stop_trigger` → Tag as "risk_zero_trailing" (confirmed trailing SL in profit)
  - If `current_price <= stop_trigger` → Tag as "suspicious_stop" (SL above current price is wrong!)
  
- **SHORT position**:
  - If `current_price < stop_trigger` → Tag as "risk_zero_trailing" (confirmed trailing SL in profit)
  - If `current_price >= stop_trigger` → Tag as "suspicious_stop" (SL below current price is wrong!)

**If current price is NOT available (fallback):**
- Use percentage-based check (within 0.5% of entry = "risk_zero_trailing", else "suspicious_stop")

### Implementation Details:

1. **Batch Price Fetching**: Current prices are fetched in batch using `kite.ltp()` for all positions at once (efficient)
2. **Optional Parameter**: `kite` parameter is optional in `compute_total_open_exposure()` - if not provided, falls back to percentage-based logic
3. **Graceful Degradation**: If price fetch fails, the system continues with fallback logic (no crashes)

This ensures:
- **Accurate tagging**: Uses real-time market data to distinguish trailing SL from wrong stop selection
- **Performance**: Batch fetching minimizes API calls
- **Reliability**: Falls back gracefully if price data unavailable
