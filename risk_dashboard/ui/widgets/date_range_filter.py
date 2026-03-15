"""
Reusable Date Range Filter: popover with two calendars and presets.
- Opens instantly (no API on open); only calls onChangeFinal when range is finalized.
- Preset click or complete manual range (From + To) → commit and close.
- Click outside → close without changing (incomplete selection discarded).
Uses st.popover + st.fragment so only this block reruns until finalization.
Requires Streamlit >= 1.29 (popover) and >= 1.37 (fragment) for no-lag behavior.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Callable, Optional

import streamlit as st

_HAS_FRAGMENT = getattr(st, "fragment", None) is not None
_HAS_POPOVER = getattr(st, "popover", None) is not None


def _start_of_week(d: date, week_start: str) -> date:
    """Monday = 0; week_start 'Monday' -> start is Monday."""
    w = d.weekday()
    if week_start and "mon" in (week_start or "").lower():
        return d - timedelta(days=w)
    return d - timedelta(days=w)


def _preset_to_range(preset: str, today: date, week_start: str) -> tuple[date, date]:
    if preset == "THIS_WEEK":
        start = _start_of_week(today, week_start)
        return (start, today)
    if preset == "THIS_MONTH":
        return (date(today.year, today.month, 1), today)
    if preset == "THIS_YEAR":
        return (date(today.year, 1, 1), today)
    return (today, today)


def format_display_value(value_from: Optional[date], value_to: Optional[date]) -> str:
    """Input label: YYYY-MM-DD - YYYY-MM-DD."""
    if value_from is None and value_to is None:
        return "Select date range"
    if value_from is not None and value_to is not None:
        return f"{value_from.isoformat()} - {value_to.isoformat()}"
    if value_from is not None:
        return f"{value_from.isoformat()} - …"
    return "… - " + (value_to.isoformat() if value_to is not None else "…")


def date_range_filter(
    value_from: Optional[date],
    value_to: Optional[date],
    onChangeFinal: Callable[[date, date], None],
    week_start: str = "Monday",
    today: Optional[date] = None,
    session_key_prefix: str = "dr",
) -> None:
    """
    Render a single date-range control: one popover trigger showing the range;
    inside: presets (This week / This month / This year) and two side-by-side
    date pickers (From, To). No Apply/Cancel; finalization is automatic.

    - value_from, value_to: committed range (what drives API).
    - onChangeFinal(from_date, to_date): called once when range is finalized
      (preset clicked or both From and To set for manual range). Caller should
      update committed state and rerun (e.g. st.rerun()) so backend runs.
    - week_start: for "This week" (e.g. "Monday").
    - session_key_prefix: prefix for widget/session keys to avoid clashes.
    """
    today = today or date.today()
    # Normalize to date if passed as string
    if isinstance(value_from, str):
        try:
            value_from = datetime.fromisoformat(value_from.replace("Z", "+00:00")).date()
        except Exception:
            value_from = today
    if isinstance(value_to, str):
        try:
            value_to = datetime.fromisoformat(value_to.replace("Z", "+00:00")).date()
        except Exception:
            value_to = today
    if value_from is None:
        value_from = today
    if value_to is None:
        value_to = today
    # Ensure valid range
    if value_from > value_to:
        value_from, value_to = value_to, value_from

    committed_from, committed_to = value_from, value_to
    label = format_display_value(committed_from, committed_to)

    if not _HAS_POPOVER:
        # Fallback: expander with presets + two date_inputs (no popover; full rerun on each change)
        st.caption("Date range (Streamlit 1.29+ recommended for popover)")
        with st.expander(label, expanded=False):
            st.caption("Presets")
            p1, p2, p3 = st.columns(3)
            for col, (preset, preset_label) in zip([p1, p2, p3], [
                ("THIS_WEEK", "This week"),
                ("THIS_MONTH", "This month"),
                ("THIS_YEAR", "This year"),
            ]):
                with col:
                    if st.button(preset_label, key=f"{session_key_prefix}_preset_{preset}", use_container_width=True):
                        start, end = _preset_to_range(preset, today, week_start)
                        onChangeFinal(start, end)
                        st.rerun()
            c1, c2 = st.columns(2)
            with c1:
                new_from = st.date_input("From", value=committed_from, key=f"{session_key_prefix}_from", label_visibility="collapsed")
            with c2:
                new_to = st.date_input("To", value=committed_to, key=f"{session_key_prefix}_to", label_visibility="collapsed")
            if new_from != committed_from or new_to != committed_to:
                if new_to < new_from:
                    new_from, new_to = new_to, new_from
                onChangeFinal(new_from, new_to)
                st.rerun()
        return

    # Use fragment so only this block reruns when user interacts with popover
    # (no full-page rerun / no API until finalization)
    def _popover_content():
        # Draft: init from committed when we're just showing the popover
        draft_from_s = st.session_state.get(f"{session_key_prefix}_draft_from", committed_from.isoformat())
        draft_to_s = st.session_state.get(f"{session_key_prefix}_draft_to", committed_to.isoformat())
        try:
            draft_from = datetime.fromisoformat(draft_from_s).date()
        except Exception:
            draft_from = committed_from
        try:
            draft_to = datetime.fromisoformat(draft_to_s).date()
        except Exception:
            draft_to = committed_to

        st.caption("Presets")
        p1, p2, p3 = st.columns(3)
        for col, (preset, preset_label) in zip([p1, p2, p3], [
            ("THIS_WEEK", "This week"),
            ("THIS_MONTH", "This month"),
            ("THIS_YEAR", "This year"),
        ]):
            with col:
                if st.button(preset_label, key=f"{session_key_prefix}_preset_{preset}", use_container_width=True):
                    start, end = _preset_to_range(preset, today, week_start)
                    onChangeFinal(start, end)
                    st.session_state.pop(f"{session_key_prefix}_draft_from", None)
                    st.session_state.pop(f"{session_key_prefix}_draft_to", None)
                    st.rerun()

        st.caption("From → To")
        c_from, c_to = st.columns(2)
        with c_from:
            new_from = st.date_input("From", value=draft_from, key=f"{session_key_prefix}_from", label_visibility="collapsed")
        with c_to:
            new_to = st.date_input("To", value=draft_to, key=f"{session_key_prefix}_to", label_visibility="collapsed")

        if new_to < new_from:
            new_from, new_to = new_to, new_from

        st.session_state[f"{session_key_prefix}_draft_from"] = new_from.isoformat()
        st.session_state[f"{session_key_prefix}_draft_to"] = new_to.isoformat()

        prev_from_s = st.session_state.get(f"{session_key_prefix}_prev_from", draft_from_s)
        prev_to_s = st.session_state.get(f"{session_key_prefix}_prev_to", draft_to_s)
        st.session_state[f"{session_key_prefix}_prev_from"] = new_from.isoformat()
        st.session_state[f"{session_key_prefix}_prev_to"] = new_to.isoformat()
        user_changed_from = new_from.isoformat() != prev_from_s
        user_changed_to = new_to.isoformat() != prev_to_s
        range_differs = new_from != committed_from or new_to != committed_to
        if (user_changed_from or user_changed_to) and range_differs:
            onChangeFinal(new_from, new_to)
            for k in [f"{session_key_prefix}_draft_from", f"{session_key_prefix}_draft_to",
                      f"{session_key_prefix}_prev_from", f"{session_key_prefix}_prev_to"]:
                st.session_state.pop(k, None)
            st.rerun()

    if _HAS_FRAGMENT:
        @st.fragment
        def _wrapped():
            with st.popover(label, type="secondary"):
                _popover_content()
        _wrapped()
    else:
        with st.popover(label, type="secondary"):
            _popover_content()


# -----------------------------------------------------------------------------
# ACCEPTANCE CHECKLIST (Date Range Filter)
# -----------------------------------------------------------------------------
# [ ] Preset click (This week / This month / This year) closes popover immediately
#     and calls onChangeFinal once with the preset range; backend/API runs only then.
# [ ] Manual selection: first click sets From, second click sets To; after To is set,
#     popover closes and onChangeFinal is called once; no API before that.
# [ ] If second click (To) is earlier than From, range is normalized (swap) and
#     the final range is valid (from <= to).
# [ ] Click outside popover closes it without calling onChangeFinal; incomplete
#     selection is discarded; no API calls.
# [ ] No lag on open: opening the popover does not trigger fetch/API (fragment
#     reruns only when interacting inside the popover until finalization).
# [ ] Input label shows YYYY-MM-DD - YYYY-MM-DD (e.g. 2026-02-01 - 2026-02-18).
# [ ] Presets: This week = startOfWeek(today, Monday) → today; This month = 1st → today;
#     This year = Jan 1 → today.
# [ ] No Apply/Cancel buttons; finalization is automatic as above.
