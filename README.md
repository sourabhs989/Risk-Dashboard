# Risk Management Dashboard

A personal trading risk-management dashboard for discretionary F&O trading using Zerodha Kite APIs.

## Setup

### 1. Virtual environment (recommended on macOS / Homebrew Python)

If you see `externally-managed-environment` when running `pip install`, use a venv:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Then install dependencies (step 2).

### 2. Install Dependencies

```bash
pip install -r requirements.txt
```

### 3. Configure Environment Variables

Create a `.env` file in the project root with your Kite API credentials:

```bash
KITE_API_KEY=your_api_key_here
KITE_API_SECRET=your_api_secret_here
```

### 4. Authenticate with Kite

**Simplified Authentication (Recommended):**

1. Run the Streamlit app (see below)
2. Navigate to the **"Authentication"** page in the sidebar
3. Click the login URL link
4. Login with your Zerodha credentials
5. After login, copy the **entire redirect URL** (or just the `request_token` value)
6. Paste it into the authentication page and click "Authenticate"

That's it! The token is automatically stored and you can use the dashboard.

**Note:** You'll need to authenticate daily as Kite tokens expire at end of day.

**Alternative (Command Line):**

If you prefer command line:
```python
from risk_dashboard.kite_auth import generate_and_store_access_token

# Replace with your request_token from the URL
generate_and_store_access_token("your_request_token_here")
```

## Running the App

From the project root directory, run:

```bash
streamlit run risk_dashboard/ui/app_streamlit.py
```

The app will open in your browser at `http://localhost:8501`

## Features

- **Main Dashboard**: Real-time margin utilization monitoring with color-coded indicators
- **Open Exposure Widget**: Calculate total open risk across positions based on stop-loss orders
  - Shows total exposure in ₹ and % of risk capital
  - Identifies unprotected positions (no stop-loss coverage)
  - Top 5 risk contributors table
  - Configurable thresholds (green/yellow/red)
- **Risk Assessment**: Automated risk rule checks with BREACH/WARN/OK status
- **Configuration Page**: Edit risk thresholds and parameters through the UI
- **Multi-segment Support**: Monitor equity and commodity segments

## Project Structure

```
risk_dashboard/
├── broker/          # Kite API integration
├── risk/            # Risk engine and rules
│   └── open_exposure.py  # Open exposure calculation logic
├── storage/         # Configuration storage (SQLite)
├── ui/              # Streamlit dashboard
│   ├── app_streamlit.py  # Main dashboard
│   └── pages/       # Multi-page app pages
│       ├── inputs.py     # Configuration page
│       └── demo.py       # Widget demo page
└── widgets/         # Reusable UI widgets
    ├── margin_utilization.py  # Margin widget
    └── open_exposure.py       # Open exposure widget
```

## Configuration

Configuration is stored in `~/.kite/risk_dashboard.db` and can be edited via the "Inputs" page in the dashboard.

Default thresholds:
- Max Used Margin: 66%
- Green Threshold: 55%
- Yellow Threshold: 66%
- Open Exposure Green Threshold: 1.5%
- Open Exposure Yellow Threshold: 3.0%
- Risk Capital: ₹10,00,000

## Environment Variables / Secrets

The dashboard requires Kite API credentials. You can provide them via:

### Option 1: Environment Variables (`.env` file)
Create a `.env` file in the project root:
```
KITE_API_KEY=your_api_key_here
KITE_API_SECRET=your_api_secret_here
```

### Option 2: Streamlit Secrets
Create `.streamlit/secrets.toml`:
```toml
[secrets]
KITE_API_KEY = "your_api_key_here"
KITE_API_SECRET = "your_api_secret_here"
```

**Note**: Access tokens are stored in `~/.kite/kite_token.json` after initial authentication.
