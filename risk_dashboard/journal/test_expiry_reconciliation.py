"""
Unit tests for expiry_reconciliation.parse_expiry_date and last weekday of month.
"""
from datetime import date

import pytest

from risk_dashboard.journal.expiry_reconciliation import (
    compute_last_weekday_of_month,
    parse_expiry_date,
)


def test_weekly_6_nifty_2621725400_ce() -> None:
    """NIFTY2621725400CE -> date part 26217 -> 5 digits YYMDD: YY=26, M=2, DD=17 -> 2026-02-17."""
    exp, parse_type = parse_expiry_date("NIFTY2621725400CE")
    assert exp == date(2026, 2, 17)
    assert parse_type == "weekly_5"


def test_weekly_6_nifty_26121725400_ce() -> None:
    """NIFTY26121725400CE -> date part 261217 -> 6 digits YYMMDD: YY=26, MM=12, DD=17 -> 2026-12-17."""
    exp, parse_type = parse_expiry_date("NIFTY26121725400CE")
    assert exp == date(2026, 12, 17)
    assert parse_type == "weekly_6"


def test_monthly_nifty_26_feb_25700_ce() -> None:
    """NIFTY26FEB25700CE -> last Tuesday of Feb 2026."""
    exp, parse_type = parse_expiry_date("NIFTY26FEB25700CE")
    assert parse_type == "monthly"
    # Last Tuesday of Feb 2026: Feb has 28 days; 28 is Saturday; 24 is Tuesday
    expected = date(2026, 2, 24)
    assert exp == expected


def test_compute_last_weekday_of_month() -> None:
    """Last Tuesday of Feb 2026."""
    d = compute_last_weekday_of_month(2026, 2, 1)  # 1 = Tuesday
    assert d == date(2026, 2, 24)
    assert d.weekday() == 1


def test_parse_invalid_returns_none() -> None:
    """Symbols we can't parse return (None, None)."""
    assert parse_expiry_date("") == (None, None)
    assert parse_expiry_date("CASH") == (None, None)
    assert parse_expiry_date("NIFTY") == (None, None)
