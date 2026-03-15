"""
Tests for expiry-driven reconciliation.
Run: pytest risk_dashboard/journal/test_expiry_recon.py -v
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any
from unittest.mock import MagicMock

import pytest

from risk_dashboard.journal.expiry_recon import (
    is_expiry_tracked_instrument,
    get_current_broker_open_symbols,
    find_matching_net_position,
)
from risk_dashboard.journal.models import TradeRow


def _trade(
    exchange: str = "NFO",
    tradingsymbol: str = "NIFTY25FEB25000CE",
    instrument_type: str = "CE",
    segment: str = "NFO-OPT",
    expiry_date: str = "2025-02-27",
    **kw,
) -> Any:
    t = MagicMock(spec=TradeRow)
    t.exchange = exchange
    t.tradingsymbol = tradingsymbol
    t.instrument_type = instrument_type
    t.segment = segment
    t.expiry_date = expiry_date
    t.status = "OPEN"
    t.id = 1
    t.total_entry_qty = 50
    for k, v in kw.items():
        setattr(t, k, v)
    return t


class TestIsExpiryTrackedInstrument:
    def test_fut(self):
        t = _trade(instrument_type="FUT")
        assert is_expiry_tracked_instrument(t) is True

    def test_ce(self):
        t = _trade(instrument_type="CE")
        assert is_expiry_tracked_instrument(t) is True

    def test_nfo_exchange(self):
        t = _trade(exchange="NFO", instrument_type="", segment="")
        assert is_expiry_tracked_instrument(t) is True

    def test_mcx_exchange(self):
        t = _trade(exchange="MCX", instrument_type="", segment="")
        assert is_expiry_tracked_instrument(t) is True

    def test_equity_not_tracked(self):
        t = _trade(exchange="NSE", instrument_type="EQ", segment="NSE")
        assert is_expiry_tracked_instrument(t) is False


class TestGetCurrentBrokerOpenSymbols:
    def test_empty(self):
        assert get_current_broker_open_symbols({}) == set()
        assert get_current_broker_open_symbols({"net": []}) == set()

    def test_nonzero_quantity(self):
        pos = {
            "net": [
                {"tradingsymbol": "NIFTY25FEB25000CE", "quantity": 50},
                {"tradingsymbol": "BANKNIFTY25FEBFUT", "quantity": -10},
            ]
        }
        assert get_current_broker_open_symbols(pos) == {"NIFTY25FEB25000CE", "BANKNIFTY25FEBFUT"}

    def test_zero_quantity_excluded(self):
        pos = {"net": [{"tradingsymbol": "X", "quantity": 0}]}
        assert get_current_broker_open_symbols(pos) == set()


class TestFindMatchingNetPosition:
    def test_match(self):
        t = _trade(exchange="NFO", tradingsymbol="NIFTY25FEB25000CE")
        net = [{"exchange": "NFO", "tradingsymbol": "NIFTY25FEB25000CE", "quantity": 50}]
        m = find_matching_net_position(t, net)
        assert m is not None
        assert m["quantity"] == 50

    def test_no_match(self):
        t = _trade(exchange="NFO", tradingsymbol="NIFTY25FEB25000CE")
        net = [{"exchange": "NFO", "tradingsymbol": "OTHER", "quantity": 50}]
        assert find_matching_net_position(t, net) is None

    def test_zero_quantity_no_match(self):
        t = _trade(exchange="NFO", tradingsymbol="NIFTY25FEB25000CE")
        net = [{"exchange": "NFO", "tradingsymbol": "NIFTY25FEB25000CE", "quantity": 0}]
        assert find_matching_net_position(t, net) is None
