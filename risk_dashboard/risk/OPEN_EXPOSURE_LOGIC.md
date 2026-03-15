# Open Exposure Calculation Logic - Detailed Explanation

## Overview

The Open Exposure calculation determines the **maximum potential loss (in ₹)** if all your current open positions hit their stop-loss orders right now. This is a critical risk metric that helps you understand your total exposure at any given moment.

## Core Concept

**Open Exposure = Sum of (Risk per Position × Covered Quantity)**

Where:
- **Risk per Position** = Maximum loss per unit if stop-loss is triggered
- **Covered Quantity** = Position quantity that has active stop-loss protection
- **Unprotected Quantity** = Position quantity without stop-loss (warns you but doesn't contribute to risk calculation)

---

## Step-by-Step Calculation Flow

### Step 1: Filter Open Positions

**Function:** `filter_open_positions(positions)`

**What it does:**
- Takes the raw positions data from Kite API (which includes both day and net positions)
- Extracts the `"net"` array (your net positions across all segments)
- Filters to only include positions where `quantity != 0`

**Why:**
- Closed positions (qty = 0) don't have any risk
- Only open positions can hit stop-loss

**Example:**
```python
# Input from Kite API:
positions = {
    "net": [
        {"tradingsymbol": "NIFTY25JANFUT", "quantity": 50, ...},   # ✅ Open
        {"tradingsymbol": "RELIANCE", "quantity": 0, ...},         # ❌ Closed
        {"tradingsymbol": "TCS", "quantity": -25, ...},            # ✅ Open (SHORT)
    ]
}

# Output:
open_positions = [
    {"tradingsymbol": "NIFTY25JANFUT", "quantity": 50, ...},
    {"tradingsymbol": "TCS", "quantity": -25, ...},
]
```

---

### Step 2: Match Stop-Loss Orders to Each Position

**Function:** `match_sl_orders_to_position(position, orders, gtt_orders)`

**What it does:**
For each open position, finds all matching active stop-loss orders from **both regular orders and GTT (Good Till Triggered) orders**.

**Two Types of Stop-Loss Orders Checked:**

#### A. Regular Stop-Loss Orders

**Matching Criteria (ALL must be true):**

1. **Order Type Check:**
   - Order must be `"SL"` (Stop-Loss) or `"SL-M"` (Stop-Loss Market)
   - Excludes: Regular market/limit orders

2. **Symbol & Exchange Match:**
   - `order.tradingsymbol == position.tradingsymbol`
   - `order.exchange == position.exchange`
   - Example: Both must be "NIFTY25JANFUT" on "NFO"

3. **Transaction Type Match (Critical!):**
   - **LONG position** (qty > 0) → Needs **SELL** stop-loss
   - **SHORT position** (qty < 0) → Needs **BUY** stop-loss
   - Why? You need to exit the position in the opposite direction

4. **Order Status Check:**
   - Includes: `OPEN`, `TRIGGER_PENDING` (active orders)
   - Excludes: `COMPLETE`, `CANCELLED`, `REJECTED` (inactive orders)

5. **Trigger Price Validation:**
   - Must have valid `trigger_price` (not None, numeric)
   - This is the price at which the SL will trigger

#### B. GTT (Good Till Triggered) Stop-Loss Orders

**GTT orders are conditional orders that trigger when price conditions are met.** They can also act as stop-loss orders.

**Matching Criteria for GTT Orders:**

1. **GTT Status Check:**
   - GTT must be `"ACTIVE"` or `"OPEN"`
   - Excludes: `TRIGGERED`, `CANCELLED`, `DISABLED`

2. **Condition Type Match:**
   - **LONG position** → GTT condition must be `"lt"` (less than) - triggers when price goes DOWN
   - **SHORT position** → GTT condition must be `"gt"` (greater than) - triggers when price goes UP
   - This ensures the GTT acts as a stop-loss (exits when price moves against you)

3. **Condition Price:**
   - Must have valid `condition.price` (the trigger price)
   - This is equivalent to `trigger_price` in regular SL orders

4. **GTT Orders Match:**
   - The GTT must contain orders that match the position:
     - `tradingsymbol` and `exchange` match
     - `transaction_type` matches (SELL for LONG, BUY for SHORT)
   - Quantity is summed from all matching orders within the GTT

5. **Symbol & Exchange Match:**
   - Same as regular orders - must match position exactly

**Example with Regular Orders:**
```python
# Position:
position = {
    "tradingsymbol": "NIFTY25JANFUT",
    "exchange": "NFO",
    "quantity": 50,  # LONG position
    ...
}

# Regular Orders (from Kite API):
orders = [
    {
        "tradingsymbol": "NIFTY25JANFUT",
        "exchange": "NFO",
        "order_type": "SL",
        "transaction_type": "SELL",  # ✅ Matches LONG position
        "status": "OPEN",
        "trigger_price": 22000.0,
        "quantity": 50,
    },
    {
        "tradingsymbol": "NIFTY25JANFUT",
        "exchange": "NFO",
        "order_type": "SL",
        "transaction_type": "BUY",  # ❌ Wrong direction for LONG
        "status": "OPEN",
        ...
    },
]

# GTT Orders (from Kite API):
gtt_orders = [
    {
        "id": 12345,
        "status": "ACTIVE",
        "condition": {
            "type": "lt",  # ✅ Less than - triggers when price goes DOWN (for LONG)
            "price": 21900.0,  # Trigger price
        },
        "orders": [
            {
                "tradingsymbol": "NIFTY25JANFUT",
                "exchange": "NFO",
                "transaction_type": "SELL",  # ✅ Matches LONG position
                "quantity": 30,
            }
        ],
    },
]

# Output: Both regular SL and GTT SL match
matching_orders = [
    {
        "tradingsymbol": "NIFTY25JANFUT",
        "order_type": "SL",
        "transaction_type": "SELL",
        "trigger_price": 22000.0,
        "quantity": 50,
        ...
    },
    {
        "tradingsymbol": "NIFTY25JANFUT",
        "order_type": "GTT-SL",  # Marked as GTT-based
        "transaction_type": "SELL",
        "trigger_price": 21900.0,
        "quantity": 30,
        "gtt_id": 12345,
        ...
    },
]
```

**Key Points:**
- Both regular SL orders and GTT orders are checked
- GTT orders are normalized to look like regular SL orders for processing
- Total covered quantity = sum of all matching orders (regular + GTT)

**Why this matters:**
- A LONG position with a BUY stop-loss doesn't protect you (it would open more, not close)
- Only correctly matched SL orders provide real protection

---

### Step 3: Calculate Covered vs Unprotected Quantity

**Function:** `compute_position_risk()` (first part)

**What it does:**
Determines how much of the position is protected by stop-loss orders.

**Logic:**
```python
# Sum up all matching SL order quantities
total_sl_qty = sum(order.quantity for order in matching_orders)

# Covered quantity = minimum of (position quantity, total SL quantity)
covered_qty = min(abs(position_quantity), total_sl_qty)

# Unprotected = remainder
unprotected_qty = abs(position_quantity) - covered_qty
```

**Examples:**

**Example 1: Fully Protected**
```python
Position: 50 units LONG
SL Orders: 1 order for 50 units
→ covered_qty = 50
→ unprotected_qty = 0 ✅
```

**Example 2: Partially Protected**
```python
Position: 100 units LONG
SL Orders: 1 order for 60 units
→ covered_qty = 60
→ unprotected_qty = 40 ⚠️ (WARNING!)
```

**Example 3: Over-Protected (Multiple SL Orders)**
```python
Position: 50 units LONG
SL Orders: 
  - Order 1: 30 units
  - Order 2: 25 units
→ total_sl_qty = 55
→ covered_qty = min(50, 55) = 50
→ unprotected_qty = 0 ✅
```

**Example 4: No Protection**
```python
Position: 50 units LONG
SL Orders: [] (none found)
→ covered_qty = 0
→ unprotected_qty = 50 🚨 (BIG WARNING!)
```

**Important:** Only `covered_qty` contributes to risk calculation. `unprotected_qty` is tracked for warnings but has zero risk (because we can't calculate risk without a stop-loss price).

---

### Step 4: Calculate Risk Per Unit

**Function:** `compute_position_risk()` (risk calculation part)

**What it does:**
Calculates the maximum loss per unit if the stop-loss is triggered.

**Formula for LONG positions:**
```python
per_unit_risk = max(0, entry_price - stop_price)
```

**Formula for SHORT positions:**
```python
per_unit_risk = max(0, stop_price - entry_price)
```

**Why different formulas?**

- **LONG position:** You lose money when price goes DOWN
  - Entry: ₹100, Stop: ₹95 → Risk = ₹5 per unit ✅
  - Entry: ₹100, Stop: ₹105 → Risk = 0 (stop is above entry, invalid) ❌

- **SHORT position:** You lose money when price goes UP
  - Entry: ₹100, Stop: ₹105 → Risk = ₹5 per unit ✅
  - Entry: ₹100, Stop: ₹95 → Risk = 0 (stop is below entry, invalid) ❌

**The `max(0, ...)` ensures:**
- Risk is never negative (invalid stop-losses are treated as 0 risk)
- If stop is in wrong direction, risk = 0

**Examples:**

**LONG Example:**
```python
Position: NIFTY FUTURES
  Entry Price: ₹22,500
  Stop Price: ₹22,200
  Direction: LONG
  
per_unit_risk = max(0, 22500 - 22200) = ₹300 per unit
```

**SHORT Example:**
```python
Position: RELIANCE
  Entry Price: ₹2,500
  Stop Price: ₹2,550
  Direction: SHORT
  
per_unit_risk = max(0, 2550 - 2500) = ₹50 per unit
```

---

### Step 5: Calculate Total Risk for Position

**Function:** `compute_position_risk()` (final calculation)

**Formula:**
```python
position_risk_rupees = per_unit_risk × covered_qty × multiplier
```

**Multiplier Explanation:**
- **Equity stocks:** multiplier = 1 (1 share = 1 unit)
- **Futures:** multiplier = lot size (e.g., NIFTY = 50, BANKNIFTY = 15)
- **Options:** multiplier = lot size (same as underlying)

**Why multiplier matters:**
- If you buy 1 lot of NIFTY futures (50 units), and risk is ₹300/unit
- Total risk = ₹300 × 50 = ₹15,000 (not ₹300!)

**Complete Example:**
```python
Position: NIFTY25JANFUT (Futures)
  Entry: ₹22,500
  Stop: ₹22,200
  Quantity: 50 units (1 lot)
  Multiplier: 50
  Direction: LONG
  Covered Qty: 50 (fully protected)

Calculation:
  per_unit_risk = 22500 - 22200 = ₹300
  position_risk = ₹300 × 50 × 50 = ₹7,50,000
```

**Edge Cases Handled:**
- No stop-loss: `stop_price = None` → `risk_rupees = 0`
- Invalid entry price: `avg_price = 0` → `risk_rupees = 0`
- No covered quantity: `covered_qty = 0` → `risk_rupees = 0`

---

### Step 6: Aggregate Across All Positions

**Function:** `compute_total_open_exposure()`

**What it does:**
Sums up risk from all positions to get total exposure.

**Process:**
```python
total_exposure = 0.0
for each position:
    position_risk = compute_position_risk(position, sl_orders, risk_capital)
    total_exposure += position_risk.risk_rupees
```

**Example Portfolio:**
```python
Position 1: NIFTY FUTURES
  Risk: ₹7,50,000

Position 2: RELIANCE (Equity)
  Risk: ₹5,000

Position 3: TCS (SHORT)
  Risk: ₹12,000

Total Open Exposure = ₹7,50,000 + ₹5,000 + ₹12,000 = ₹7,67,000
```

---

### Step 7: Calculate Exposure as % of Risk Capital

**Formula:**
```python
exposure_pct = (total_exposure / risk_capital) × 100
```

**Purpose:**
- Normalizes exposure relative to your trading capital
- Helps you understand if you're over-leveraged
- Enables threshold-based warnings (green/yellow/red)

**Example:**
```python
Total Exposure: ₹7,67,000
Risk Capital: ₹10,00,000

Exposure % = (7,67,000 / 10,00,000) × 100 = 76.7%
```

**Threshold Logic:**
- **Green:** exposure_pct ≤ 1.5% (very safe)
- **Yellow:** 1.5% < exposure_pct ≤ 3.0% (moderate)
- **Red:** exposure_pct > 3.0% (high risk)

---

### Step 8: Normalize Individual Position Risk Percentages

**Function:** `compute_total_open_exposure()` (normalization step)

**What it does:**
Recalculates each position's risk as a percentage of **total exposure** (not risk capital).

**Why:**
- Shows which positions contribute most to total risk
- Helps identify concentration risk
- Useful for the "Top 5 Contributors" table

**Formula:**
```python
position_risk_pct = (position_risk_rupees / total_exposure) × 100
```

**Example:**
```python
Total Exposure: ₹7,67,000

Position 1 Risk: ₹7,50,000
  → % of total = (7,50,000 / 7,67,000) × 100 = 97.8%

Position 2 Risk: ₹5,000
  → % of total = (5,000 / 7,67,000) × 100 = 0.65%

Position 3 Risk: ₹12,000
  → % of total = (12,000 / 7,67,000) × 100 = 1.56%
```

This shows Position 1 (NIFTY) dominates your risk (97.8% of total).

---

## Complete Example: End-to-End Calculation

Let's trace through a complete example:

### Input Data

**Positions:**
```python
positions = {
    "net": [
        {
            "tradingsymbol": "NIFTY25JANFUT",
            "exchange": "NFO",
            "quantity": 50,
            "average_price": 22500.0,
            "multiplier": 50,
        },
        {
            "tradingsymbol": "RELIANCE",
            "exchange": "NSE",
            "quantity": 100,
            "average_price": 2500.0,
            "multiplier": 1,
        },
    ]
}
```

**Orders:**
```python
orders = [
    {
        "tradingsymbol": "NIFTY25JANFUT",
        "exchange": "NFO",
        "order_type": "SL",
        "transaction_type": "SELL",
        "status": "OPEN",
        "trigger_price": 22200.0,
        "quantity": 50,
    },
    {
        "tradingsymbol": "RELIANCE",
        "exchange": "NSE",
        "order_type": "SL",
        "transaction_type": "SELL",
        "status": "OPEN",
        "trigger_price": 2450.0,
        "quantity": 100,
    },
]
```

**Risk Capital:** ₹10,00,000

### Calculation Steps

**Step 1: Filter Open Positions**
- Both positions have qty != 0 → Both included ✅

**Step 2: Match SL Orders**
- NIFTY: Matches (SL SELL for LONG position) ✅
- RELIANCE: Matches (SL SELL for LONG position) ✅

**Step 3: Calculate Covered Quantity**
- NIFTY: covered_qty = min(50, 50) = 50, unprotected = 0 ✅
- RELIANCE: covered_qty = min(100, 100) = 100, unprotected = 0 ✅

**Step 4: Calculate Per-Unit Risk**
- NIFTY: per_unit_risk = max(0, 22500 - 22200) = ₹300
- RELIANCE: per_unit_risk = max(0, 2500 - 2450) = ₹50

**Step 5: Calculate Position Risk**
- NIFTY: risk = ₹300 × 50 × 50 = ₹7,50,000
- RELIANCE: risk = ₹50 × 100 × 1 = ₹5,000

**Step 6: Total Exposure**
- Total = ₹7,50,000 + ₹5,000 = ₹7,55,000

**Step 7: Exposure %**
- Exposure % = (7,55,000 / 10,00,000) × 100 = 75.5%

**Step 8: Normalize Position %**
- NIFTY: (7,50,000 / 7,55,000) × 100 = 99.34%
- RELIANCE: (5,000 / 7,55,000) × 100 = 0.66%

### Final Result

```python
OpenExposureResult(
    total_exposure_rupees=755000.0,
    total_exposure_pct=75.5,  # Very high! (above 3% threshold)
    risk_capital=1000000.0,
    positions_count=2,
    unprotected_positions_count=0,
    total_unprotected_qty=0,
    position_risks=[
        PositionRisk(
            tradingsymbol="NIFTY25JANFUT",
            risk_rupees=750000.0,
            risk_pct=99.34,  # Dominates total risk
            ...
        ),
        PositionRisk(
            tradingsymbol="RELIANCE",
            risk_rupees=5000.0,
            risk_pct=0.66,
            ...
        ),
    ],
    ...
)
```

---

## Key Design Decisions

### 1. Why Only Calculate Risk for Covered Quantity?

**Answer:** We can't calculate risk without a stop-loss price. If there's no SL, we don't know where the loss would stop, so we can't quantify the risk. We warn about unprotected positions but don't include them in the total.

### 2. Why Use `max(0, ...)` in Risk Calculation?

**Answer:** Prevents negative risk (which would be invalid). If someone accidentally sets a stop-loss in the wrong direction, we treat it as 0 risk rather than negative risk.

### 3. Why Match Transaction Type (SELL for LONG, BUY for SHORT)?

**Answer:** A stop-loss must exit the position. For a LONG position, you exit by SELLing. For a SHORT position, you exit by BUYing. Matching the wrong direction means the order doesn't protect you.

### 4. Why Normalize Position Risk Percentages?

**Answer:** Shows relative contribution to total risk. This helps identify concentration risk (e.g., "90% of my risk is in one position").

### 5. Why Track Unprotected Quantity Separately?

**Answer:** Even though we can't calculate risk for unprotected positions, we need to warn the user. Unprotected positions are dangerous because losses could be unlimited (no stop-loss to cap them).

---

## Error Handling

The code handles various error scenarios:

1. **Missing/Invalid Data:**
   - Missing `average_price` → Falls back to `price` → If still missing, risk = 0
   - Missing `trigger_price` → Order excluded from matching
   - Invalid quantity → Position excluded

2. **API Failures:**
   - If positions/orders fetch fails → Shows error, uses last known data if available

3. **Edge Cases:**
   - Zero risk capital → Returns error, no calculation
   - All positions closed → Total exposure = 0
   - No matching SL orders → All quantity marked as unprotected

---

## Summary

The Open Exposure calculation is a **defensive risk metric** that:

1. ✅ Identifies all open positions
2. ✅ Matches them with protective stop-loss orders
3. ✅ Calculates maximum loss if SLs trigger
4. ✅ Warns about unprotected positions
5. ✅ Aggregates total exposure
6. ✅ Normalizes relative to risk capital
7. ✅ Provides detailed breakdown for analysis

This gives you a **real-time snapshot** of your maximum potential loss, helping you make informed risk management decisions.
