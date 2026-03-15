# Test Suite

## Running Tests

### Install test dependencies

```bash
pip install -r requirements.txt
```

This includes `pytest` which is required for running tests.

### Run all tests

```bash
pytest
```

### Run specific test file

```bash
pytest tests/test_widgets/test_margin_utilization.py
```

### Run with verbose output

```bash
pytest -v
```

### Run a specific test class or function

```bash
pytest tests/test_widgets/test_margin_utilization.py::TestFormatINRIndian
pytest tests/test_widgets/test_margin_utilization.py::TestFormatINRIndian::test_small_number
```

## Test Structure

```
tests/
├── test_widgets/          # Tests for UI widgets
│   └── test_margin_utilization.py
└── test_broker/            # Tests for broker integration
```

## Test Coverage

### Margin Utilization Widget Tests

- **FormatINRIndian**: Tests Indian number formatting (lakhs/crores)
- **ColorHex**: Tests color mapping (GREEN/YELLOW/RED)
- **MarginWidgetData**: Tests dataclass creation and immutability
- **RenderMarginUtilizationWidget**: Tests widget rendering for all scenarios
- **MarginDashboardViewIntegration**: Integration tests with real margin data

### Test Scenarios Covered

✅ **GREEN scenario**: Low margin usage (< 55%)
✅ **YELLOW scenario**: Medium margin usage (55-66%)
✅ **RED scenario**: High margin usage (> 66%)
✅ **Boundary conditions**: Exact thresholds
✅ **Edge cases**: Zero margins, 100% usage, very small percentages
