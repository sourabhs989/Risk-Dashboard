from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv


def load_env() -> None:
    """
    Loads environment variables from .env at the project root.
    Safe to call multiple times.
    """
    # project root = folder containing risk_dashboard/
    root = Path(__file__).resolve().parents[1]
    env_path = root / ".env"
    load_dotenv(dotenv_path=env_path, override=False)


def require_env(*names: str) -> None:
    """
    Raise a clear error if required env vars are missing.
    """
    missing = [n for n in names if not os.getenv(n)]
    if missing:
        raise RuntimeError(
            "Missing required environment variables: "
            + ", ".join(missing)
            + "\nCreate a .env file in the project root with these keys."
        )
