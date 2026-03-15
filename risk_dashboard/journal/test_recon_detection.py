"""
Tests for suspicious reconciliation detection.
Run: pytest risk_dashboard/journal/test_recon_detection.py -v
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch
import pytest

from risk_dashboard.journal.recon_detection import (
    load_broker_positions,
    load_journal_positions,
    compare_positions,
    NormalizedPosition,
    _position_key,
    _mismatch_key,
    _resolve_stale_flags,
    _upsert_flag,
    run_reconciliation_check,
    FLAG_BROKER_MISSING,
    FLAG_JOURNAL_MISSING,
    FLAG_QUANTITY_MISMATCH,
)


class TestPositionKey:
    def test_position_key(self):
        assert _position_key("NFO", "NIFTY25FEB25000CE", "NRML") == "NFO|NIFTY25FEB25000CE|NRML"
        assert _position_key("NFO", "X", "") == "NFO|X|"


class TestLoadBrokerPositions:
    def test_empty(self):
        kite = MagicMock()
        kite.positions.return_value = {"net": []}
        assert load_broker_positions(kite) == {}

    def test_filters_zero(self):
        kite = MagicMock()
        kite.positions.return_value = {
            "net": [
                {"exchange": "NFO", "tradingsymbol": "X", "product": "NRML", "quantity": 50},
                {"exchange": "NFO", "tradingsymbol": "Y", "product": "MIS", "quantity": 0},
            ]
        }
        out = load_broker_positions(kite)
        assert len(out) == 1
        assert "NFO|X|NRML" in out
        assert out["NFO|X|NRML"].quantity == 50
        assert out["NFO|X|NRML"].direction == "LONG"

    def test_short_direction(self):
        kite = MagicMock()
        kite.positions.return_value = {
            "net": [{"exchange": "NFO", "tradingsymbol": "X", "product": "NRML", "quantity": -10}]
        }
        out = load_broker_positions(kite)
        pos = list(out.values())[0]
        assert pos.quantity == 10
        assert pos.direction == "SHORT"


class TestLoadJournalPositions:
    def test_empty(self):
        repo = MagicMock()
        repo.get_open_trades.return_value = []
        pos, ids = load_journal_positions(repo)
        assert pos == {}
        assert ids == {}

    def test_aggregates(self):
        t1 = MagicMock()
        t1.exchange = "NFO"
        t1.tradingsymbol = "X"
        t1.product = "NRML"
        t1.net_quantity = 30
        t1.direction = "LONG"
        t1.id = 1
        t2 = MagicMock()
        t2.exchange = "NFO"
        t2.tradingsymbol = "X"
        t2.product = "NRML"
        t2.net_quantity = 20
        t2.direction = "LONG"
        t2.id = 2
        repo = MagicMock()
        repo.get_open_trades.return_value = [t1, t2]
        pos, ids = load_journal_positions(repo)
        assert "NFO|X|NRML" in pos
        assert pos["NFO|X|NRML"].quantity == 50
        assert sorted(ids["NFO|X|NRML"]) == [1, 2]


class TestComparePositions:
    def test_broker_missing_in_journal(self):
        broker = {"NFO|X|NRML": NormalizedPosition("NFO", "X", "NRML", 50, "LONG")}
        journal = {}
        ids = {}
        m = compare_positions(broker, journal, ids)
        assert len(m) == 1
        assert m[0]["flag_type"] == FLAG_BROKER_MISSING
        assert m[0]["broker_quantity"] == 50
        assert m[0]["journal_quantity"] is None

    def test_journal_missing_in_broker(self):
        broker = {}
        journal = {"NFO|X|NRML": NormalizedPosition("NFO", "X", "NRML", 50, "LONG")}
        ids = {"NFO|X|NRML": [1]}
        m = compare_positions(broker, journal, ids)
        assert len(m) == 1
        assert m[0]["flag_type"] == FLAG_JOURNAL_MISSING
        assert m[0]["broker_quantity"] is None
        assert m[0]["journal_quantity"] == 50

    def test_quantity_mismatch(self):
        broker = {"NFO|X|NRML": NormalizedPosition("NFO", "X", "NRML", 50, "LONG")}
        journal = {"NFO|X|NRML": NormalizedPosition("NFO", "X", "NRML", 30, "LONG")}
        ids = {"NFO|X|NRML": [1]}
        m = compare_positions(broker, journal, ids)
        assert len(m) == 1
        assert m[0]["flag_type"] == FLAG_QUANTITY_MISMATCH
        assert m[0]["broker_quantity"] == 50
        assert m[0]["journal_quantity"] == 30

    def test_clean_state(self):
        p = NormalizedPosition("NFO", "X", "NRML", 50, "LONG")
        broker = {"NFO|X|NRML": p}
        journal = {"NFO|X|NRML": p}
        m = compare_positions(broker, journal, {})
        assert len(m) == 0


class TestMismatchKey:
    def test_key(self):
        m = {"flag_type": FLAG_BROKER_MISSING, "exchange": "NFO", "tradingsymbol": "X", "product": "NRML"}
        assert _mismatch_key(m) == "BROKER_OPEN_MISSING_IN_JOURNAL|NFO|X|NRML"


class TestRunReconciliationCheck:
    @pytest.fixture
    def journal_db(self, tmp_path, monkeypatch):
        db_path = tmp_path / "journal.db"
        monkeypatch.setattr("risk_dashboard.journal.settings.JOURNAL_DB_PATH", db_path)
        monkeypatch.setattr("risk_dashboard.journal.db.JOURNAL_DB_PATH", db_path)
        from risk_dashboard.journal.db import init_journal_db
        init_journal_db()

    def test_clean_produces_zero_flags(self, journal_db):
        kite = MagicMock()
        kite.positions.return_value = {"net": []}
        with patch("risk_dashboard.journal.recon_detection.JournalRepository") as Repo:
            repo = MagicMock()
            repo.get_open_trades.return_value = []
            Repo.return_value = repo
            summary = run_reconciliation_check(kite, repo)
        assert summary.flags_open == 0
        assert summary.system_health == "CLEAN"
        assert summary.total_broker_positions == 0
        assert summary.total_journal_positions == 0

    def test_broker_position_not_in_journal_creates_flag(self, journal_db):
        kite = MagicMock()
        kite.positions.return_value = {
            "net": [{"exchange": "NFO", "tradingsymbol": "X", "product": "NRML", "quantity": 50}]
        }
        with patch("risk_dashboard.journal.recon_detection.JournalRepository") as Repo:
            repo = MagicMock()
            repo.get_open_trades.return_value = []
            Repo.return_value = repo
            summary = run_reconciliation_check(kite, repo)
        assert summary.flags_open == 1
        assert summary.broker_missing_count == 1
        assert summary.system_health == "CRITICAL"

    def test_repeated_run_does_not_duplicate_flags(self, journal_db):
        kite = MagicMock()
        kite.positions.return_value = {
            "net": [{"exchange": "NFO", "tradingsymbol": "X", "product": "NRML", "quantity": 50}]
        }
        with patch("risk_dashboard.journal.recon_detection.JournalRepository") as Repo:
            repo = MagicMock()
            repo.get_open_trades.return_value = []
            Repo.return_value = repo
            s1 = run_reconciliation_check(kite, repo)
            s2 = run_reconciliation_check(kite, repo)
        assert s1.flags_open == 1
        assert s2.flags_open == 1
        assert s2.flags_created == 0
        assert s2.flags_resolved_this_run == 0

    def test_mismatch_fixed_auto_resolves_flag(self, journal_db):
        t = MagicMock()
        t.exchange = "NFO"
        t.tradingsymbol = "X"
        t.product = "NRML"
        t.net_quantity = 50
        t.direction = "LONG"
        t.id = 1
        kite = MagicMock()
        kite.positions.return_value = {
            "net": [{"exchange": "NFO", "tradingsymbol": "X", "product": "NRML", "quantity": 50}]
        }
        with patch("risk_dashboard.journal.recon_detection.JournalRepository") as Repo:
            repo = MagicMock()
            repo.get_open_trades.return_value = []
            Repo.return_value = repo
            s1 = run_reconciliation_check(kite, repo)
            assert s1.flags_open == 1
            assert s1.broker_missing_count == 1
            repo.get_open_trades.return_value = [t]
            s2 = run_reconciliation_check(kite, repo)
        assert s2.flags_open == 0
        assert s2.flags_resolved_this_run == 1
        assert s2.system_health == "CLEAN"

    def test_resolved_flags_remain_in_db(self, journal_db):
        from risk_dashboard.journal.recon_detection import get_recon_flags
        kite = MagicMock()
        kite.positions.return_value = {
            "net": [{"exchange": "NFO", "tradingsymbol": "X", "product": "NRML", "quantity": 50}]
        }
        with patch("risk_dashboard.journal.recon_detection.JournalRepository") as Repo:
            repo = MagicMock()
            repo.get_open_trades.return_value = []
            run_reconciliation_check(kite, repo)
            repo.get_open_trades.return_value = [
                MagicMock(exchange="NFO", tradingsymbol="X", product="NRML", net_quantity=50, direction="LONG", id=1)
            ]
            run_reconciliation_check(kite, repo)
        open_flags = get_recon_flags(status="OPEN")
        resolved_flags = get_recon_flags(status="RESOLVED")
        assert len(open_flags) == 0
        assert len(resolved_flags) >= 1
