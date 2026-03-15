"""
Unit tests for margin utilization widget.

Tests all scenarios: GREEN, YELLOW, and RED indicators.
"""
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Add project root to path
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from risk_dashboard.ui.widgets.margin_utilization import (
    MarginWidgetData,
    _color_hex,
    format_inr_indian,
    render_margin_utilization_widget,
)
from risk_dashboard.broker.kite_normalize import margin_dashboard_view


class TestFormatINRIndian:
    """Tests for Indian number formatting."""

    def test_small_number(self):
        """Test numbers <= 3 digits."""
        assert format_inr_indian(123.45) == "₹123.45"
        assert format_inr_indian(99.99) == "₹99.99"
        assert format_inr_indian(0.50) == "₹0.50"

    def test_medium_number(self):
        """Test numbers 4-6 digits (lakhs)."""
        assert format_inr_indian(123456.78) == "₹1,23,456.78"
        assert format_inr_indian(999999.99) == "₹9,99,999.99"
        assert format_inr_indian(100000.00) == "₹1,00,000.00"

    def test_large_number(self):
        """Test numbers 7+ digits (crores)."""
        assert format_inr_indian(12345678.90) == "₹1,23,45,678.90"
        assert format_inr_indian(1099236.99) == "₹10,99,236.99"
        assert format_inr_indian(1408915.29) == "₹14,08,915.29"

    def test_very_large_number(self):
        """Test very large numbers."""
        assert format_inr_indian(1234567890.12) == "₹1,23,45,67,890.12"
        assert format_inr_indian(999999999.99) == "₹99,99,99,999.99"

    def test_negative_number(self):
        """Test negative numbers."""
        assert format_inr_indian(-123.45) == "-₹123.45"
        assert format_inr_indian(-123456.78) == "-₹1,23,456.78"

    def test_zero(self):
        """Test zero."""
        assert format_inr_indian(0.0) == "₹0.00"
        assert format_inr_indian(0) == "₹0.00"

    def test_custom_decimals(self):
        """Test custom decimal places."""
        assert format_inr_indian(123.456, decimals=0) == "₹123"
        assert format_inr_indian(123.456, decimals=1) == "₹123.5"
        assert format_inr_indian(123.456, decimals=3) == "₹123.456"


class TestColorHex:
    """Tests for color hex mapping."""

    def test_green(self):
        """Test GREEN color."""
        assert _color_hex("GREEN") == "#16a34a"

    def test_yellow(self):
        """Test YELLOW color."""
        assert _color_hex("YELLOW") == "#eab308"

    def test_red(self):
        """Test RED color."""
        assert _color_hex("RED") == "#dc2626"


class TestMarginWidgetData:
    """Tests for MarginWidgetData dataclass."""

    def test_create_with_all_fields(self):
        """Test creating widget data with all fields."""
        data = MarginWidgetData(
            used_pct=0.5,
            indicator="GREEN",
            available_margin=100000.0,
            used_margin=50000.0,
        )
        assert data.used_pct == 0.5
        assert data.indicator == "GREEN"
        assert data.available_margin == 100000.0
        assert data.used_margin == 50000.0

    def test_create_with_optional_fields_none(self):
        """Test creating widget data with optional fields as None."""
        data = MarginWidgetData(used_pct=0.5, indicator="GREEN")
        assert data.used_pct == 0.5
        assert data.indicator == "GREEN"
        assert data.available_margin is None
        assert data.used_margin is None

    def test_immutable(self):
        """Test that dataclass is frozen (immutable)."""
        data = MarginWidgetData(used_pct=0.5, indicator="GREEN")
        with pytest.raises(Exception):  # Frozen dataclass raises exception on mutation
            data.used_pct = 0.6


class TestRenderMarginUtilizationWidget:
    """Tests for widget rendering."""

    @patch("risk_dashboard.ui.widgets.margin_utilization.st")
    def test_render_green_scenario(self, mock_st):
        """Test rendering GREEN scenario."""
        data = MarginWidgetData(
            used_pct=0.40,  # 40% - below green_max (55%)
            indicator="GREEN",
            available_margin=1000000.0,
            used_margin=400000.0,
        )

        render_margin_utilization_widget(data, title="Test Title")

        # Verify st.markdown was called
        assert mock_st.markdown.called

        # Get the HTML content
        call_args = mock_st.markdown.call_args
        html_content = call_args[0][0]

        # Verify GREEN color is used
        assert "#16a34a" in html_content
        assert "40.00%" in html_content
        assert "Test Title" in html_content
        assert "Available margin: ₹10,00,000.00" in html_content
        assert "Used margin: ₹4,00,000.00" in html_content

        # Verify unsafe_allow_html is True
        assert call_args[1]["unsafe_allow_html"] is True

    @patch("risk_dashboard.ui.widgets.margin_utilization.st")
    def test_render_yellow_scenario(self, mock_st):
        """Test rendering YELLOW scenario."""
        data = MarginWidgetData(
            used_pct=0.60,  # 60% - between green_max and yellow_max
            indicator="YELLOW",
            available_margin=500000.0,
            used_margin=300000.0,
        )

        render_margin_utilization_widget(data)

        assert mock_st.markdown.called
        html_content = mock_st.markdown.call_args[0][0]

        # Verify YELLOW color is used
        assert "#eab308" in html_content
        assert "60.00%" in html_content
        assert "Available margin: ₹5,00,000.00" in html_content
        assert "Used margin: ₹3,00,000.00" in html_content

    @patch("risk_dashboard.ui.widgets.margin_utilization.st")
    def test_render_red_scenario(self, mock_st):
        """Test rendering RED scenario."""
        data = MarginWidgetData(
            used_pct=0.75,  # 75% - above yellow_max (66%)
            indicator="RED",
            available_margin=200000.0,
            used_margin=150000.0,
        )

        render_margin_utilization_widget(data)

        assert mock_st.markdown.called
        html_content = mock_st.markdown.call_args[0][0]

        # Verify RED color is used
        assert "#dc2626" in html_content
        assert "75.00%" in html_content
        assert "Available margin: ₹2,00,000.00" in html_content
        assert "Used margin: ₹1,50,000.00" in html_content

    @patch("risk_dashboard.ui.widgets.margin_utilization.st")
    def test_render_without_margin_amounts(self, mock_st):
        """Test rendering when margin amounts are None."""
        data = MarginWidgetData(
            used_pct=0.50,
            indicator="GREEN",
            available_margin=None,
            used_margin=None,
        )

        render_margin_utilization_widget(data)

        assert mock_st.markdown.called
        html_content = mock_st.markdown.call_args[0][0]

        # Verify percentage is shown
        assert "50.00%" in html_content
        # Verify margin lines are not shown (empty strings)
        assert "Available margin:" not in html_content
        assert "Used margin:" not in html_content

    @patch("risk_dashboard.ui.widgets.margin_utilization.st")
    def test_render_edge_cases(self, mock_st):
        """Test edge cases."""
        # Zero percent
        data_zero = MarginWidgetData(used_pct=0.0, indicator="GREEN")
        render_margin_utilization_widget(data_zero)
        assert "0.00%" in mock_st.markdown.call_args[0][0]

        # 100 percent
        data_full = MarginWidgetData(used_pct=1.0, indicator="RED")
        render_margin_utilization_widget(data_full)
        assert "100.00%" in mock_st.markdown.call_args[0][0]

        # Very small percentage
        data_small = MarginWidgetData(used_pct=0.001, indicator="GREEN")
        render_margin_utilization_widget(data_small)
        assert "0.10%" in mock_st.markdown.call_args[0][0]


class TestMarginDashboardViewIntegration:
    """Integration tests for margin_dashboard_view with widget scenarios."""

    def test_green_scenario(self):
        """Test GREEN indicator scenario."""
        # Low margin usage: 30%
        margins_data = {
            "net": 700000.0,  # Available
            "utilised": {"debits": 300000.0},  # Used
        }

        dash = margin_dashboard_view(margins_data, green_max=0.55, yellow_max=0.66)

        assert dash.used_pct == pytest.approx(0.30, rel=1e-2)
        assert dash.indicator == "GREEN"
        assert dash.available_margin == 700000.0
        assert dash.used_margin == 300000.0
        assert dash.total_margin == 1000000.0

    def test_yellow_scenario(self):
        """Test YELLOW indicator scenario."""
        # Medium margin usage: 60%
        margins_data = {
            "net": 400000.0,  # Available
            "utilised": {"debits": 600000.0},  # Used
        }

        dash = margin_dashboard_view(margins_data, green_max=0.55, yellow_max=0.66)

        assert dash.used_pct == pytest.approx(0.60, rel=1e-2)
        assert dash.indicator == "YELLOW"
        assert dash.available_margin == 400000.0
        assert dash.used_margin == 600000.0
        assert dash.total_margin == 1000000.0

    def test_red_scenario(self):
        """Test RED indicator scenario."""
        # High margin usage: 75%
        margins_data = {
            "net": 250000.0,  # Available
            "utilised": {"debits": 750000.0},  # Used
        }

        dash = margin_dashboard_view(margins_data, green_max=0.55, yellow_max=0.66)

        assert dash.used_pct == pytest.approx(0.75, rel=1e-2)
        assert dash.indicator == "RED"
        assert dash.available_margin == 250000.0
        assert dash.used_margin == 750000.0
        assert dash.total_margin == 1000000.0

    def test_boundary_green_to_yellow(self):
        """Test boundary between GREEN and YELLOW."""
        # Exactly at green_max (should be YELLOW per logic: < green_max is GREEN)
        margins_data = {
            "net": 450000.0,
            "utilised": {"debits": 550000.0},  # 55% exactly
        }

        dash = margin_dashboard_view(margins_data, green_max=0.55, yellow_max=0.66)
        assert dash.used_pct == pytest.approx(0.55, rel=1e-2)
        assert dash.indicator == "YELLOW"  # >= green_max, so YELLOW

    def test_boundary_yellow_to_red(self):
        """Test boundary between YELLOW and RED."""
        # Exactly at yellow_max (should be YELLOW per logic: <= yellow_max is YELLOW)
        margins_data = {
            "net": 340000.0,
            "utilised": {"debits": 660000.0},  # 66% exactly
        }

        dash = margin_dashboard_view(margins_data, green_max=0.55, yellow_max=0.66)
        assert dash.used_pct == pytest.approx(0.66, rel=1e-2)
        assert dash.indicator == "YELLOW"  # <= yellow_max, so YELLOW

        # Just above yellow_max (should be RED)
        margins_data_red = {
            "net": 339000.0,
            "utilised": {"debits": 661000.0},  # 66.1%
        }

        dash_red = margin_dashboard_view(margins_data_red, green_max=0.55, yellow_max=0.66)
        assert dash_red.used_pct > 0.66
        assert dash_red.indicator == "RED"

    def test_zero_total_margin(self):
        """Test edge case with zero total margin."""
        margins_data = {
            "net": 0.0,
            "utilised": {"debits": 0.0},
        }

        dash = margin_dashboard_view(margins_data, green_max=0.55, yellow_max=0.66)
        assert dash.used_pct == 0.0
        assert dash.indicator == "GREEN"  # 0% < green_max
        assert dash.total_margin == 0.0

    def test_full_integration_all_scenarios(self):
        """Full integration test: create widget data from margin view for all scenarios."""
        scenarios = [
            # (available, used, expected_pct, expected_indicator)
            (700000, 300000, 0.30, "GREEN"),   # 30% - GREEN
            (450000, 550000, 0.55, "YELLOW"), # 55% - YELLOW (boundary)
            (400000, 600000, 0.60, "YELLOW"), # 60% - YELLOW
            (340000, 660000, 0.66, "YELLOW"), # 66% - YELLOW (boundary)
            (250000, 750000, 0.75, "RED"),    # 75% - RED
        ]

        for available, used, expected_pct, expected_indicator in scenarios:
            margins_data = {
                "net": float(available),
                "utilised": {"debits": float(used)},
            }

            dash = margin_dashboard_view(margins_data, green_max=0.55, yellow_max=0.66)

            assert dash.used_pct == pytest.approx(expected_pct, rel=1e-2), \
                f"Failed for available={available}, used={used}"
            assert dash.indicator == expected_indicator, \
                f"Failed indicator for {expected_pct:.0%}: got {dash.indicator}, expected {expected_indicator}"

            # Create widget data
            widget_data = MarginWidgetData(
                used_pct=dash.used_pct,
                indicator=dash.indicator,
                available_margin=dash.available_margin,
                used_margin=dash.used_margin,
            )

            # Verify widget data matches
            assert widget_data.indicator == expected_indicator
            assert widget_data.used_pct == pytest.approx(expected_pct, rel=1e-2)
