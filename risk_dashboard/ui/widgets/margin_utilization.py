from dataclasses import dataclass
from typing import Literal, Optional

import streamlit as st


Color = Literal["GREEN", "YELLOW", "RED"]


@dataclass(frozen=True)
class MarginWidgetData:
    used_pct: float                 # 0..1
    indicator: Color                # GREEN/YELLOW/RED
    available_margin: Optional[float] = None  # ₹
    used_margin: Optional[float] = None       # ₹


def _color_hex(indicator: Color) -> str:
    if indicator == "GREEN":
        return "#16a34a"
    if indicator == "YELLOW":
        return "#eab308"
    return "#dc2626"


def format_inr_indian(x: float, decimals: int = 2) -> str:
    """
    Indian numbering format:
      1099236.99 -> 10,99,236.99
      1408915.29 -> 14,08,915.29
    """
    neg = x < 0
    x = abs(float(x))

    s = f"{x:.{decimals}f}"
    parts_split = s.split(".")
    whole = parts_split[0]
    frac = parts_split[1] if len(parts_split) > 1 else ""
    
    if len(whole) <= 3:
        out_whole = whole
    else:
        last3 = whole[-3:]
        rest = whole[:-3]
        parts = []
        while len(rest) > 2:
            parts.insert(0, rest[-2:])
            rest = rest[:-2]
        if rest:
            parts.insert(0, rest)
        out_whole = ",".join(parts + [last3])

    if frac:
        out = f"₹{out_whole}.{frac}"
    else:
        out = f"₹{out_whole}"
    return f"-{out}" if neg else out


def render_margin_utilization_widget(data: MarginWidgetData, title: str = "Margin utilization") -> None:
    """
    Widget:
    - Big % used (colored)
    - Dot indicator (no 'GREEN' text)
    - Available margin (Indian format)
    - Used margin (Indian format)
    """
    pct = data.used_pct * 100
    color = _color_hex(data.indicator)

    available_line = ""
    if data.available_margin is not None:
        available_line = f"Available margin: {format_inr_indian(data.available_margin)}"

    used_line = ""
    if data.used_margin is not None:
        used_line = f"Used margin: {format_inr_indian(data.used_margin)}"

    st.markdown(
        f"""
        <div style="
            border-left: 6px solid {color};
            border-top: 1px solid rgba(255,255,255,0.14);
            border-right: 1px solid rgba(255,255,255,0.14);
            border-bottom: 1px solid rgba(255,255,255,0.14);
            border-radius: 14px;
            padding: 16px;
            background: rgba(255,255,255,0.03);
            height: 100%;
        ">
          <div style="font-size: 14px; opacity: 0.8; margin-bottom: 8px;">{title}</div>

          <div style="font-size: 40px; font-weight: 800; line-height: 1; color: {color}; margin-bottom: 10px;">
            {pct:.2f}%
          </div>

          <div style="font-size: 13px; opacity: 0.9; margin-top: 4px;">
            {available_line}
          </div>
          <div style="font-size: 13px; opacity: 0.9; margin-top: 4px;">
            {used_line}
          </div>
        </div>
        """,
        unsafe_allow_html=True
    )
