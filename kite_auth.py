import os
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Dict, Any

from kiteconnect import KiteConnect

DEFAULT_TOKEN_PATH = Path.home() / ".kite" / "kite_token.json"


def _ensure_parent_dir(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except Exception:
        return None


def _write_json(path: Path, data: Dict[str, Any]) -> None:
    _ensure_parent_dir(path)
    path.write_text(json.dumps(data, indent=2, sort_keys=True))


def get_env_credentials() -> tuple[str, str]:
    api_key = os.getenv("KITE_API_KEY")
    api_secret = os.getenv("KITE_API_SECRET")
    if not api_key or not api_secret:
        raise RuntimeError(
            "Missing env vars. Set KITE_API_KEY and KITE_API_SECRET in your environment."
        )
    return api_key, api_secret


def login_url(api_key: Optional[str] = None) -> str:
    if api_key is None:
        api_key, _ = get_env_credentials()
    return KiteConnect(api_key=api_key).login_url()


def generate_and_store_access_token(
    request_token: str,
    token_path: Path = DEFAULT_TOKEN_PATH,
) -> Dict[str, Any]:
    """
    Exchange request_token -> access_token and store only JSON-safe fields.
    """
    api_key, api_secret = get_env_credentials()
    kite = KiteConnect(api_key=api_key)

    data = kite.generate_session(request_token=request_token, api_secret=api_secret)

    access_token = data.get("access_token")
    if not access_token:
        raise RuntimeError(f"Failed to obtain access_token. Response: {data}")

    # Store only minimal JSON-serializable fields
    payload = {
        "api_key": api_key,
        "access_token": access_token,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        # keep a few useful fields if present
        "user_id": data.get("user_id"),
        "login_time": (
            data.get("login_time").isoformat()
            if hasattr(data.get("login_time"), "isoformat")
            else data.get("login_time")
        ),
    }

    _write_json(token_path, payload)
    return payload


def load_access_token(token_path: Path = DEFAULT_TOKEN_PATH) -> Optional[str]:
    data = _read_json(token_path)
    return data.get("access_token") if data else None


def get_kite(token_path: Path = DEFAULT_TOKEN_PATH) -> KiteConnect:
    api_key, _ = get_env_credentials()
    token = load_access_token(token_path)
    if not token:
        raise RuntimeError(
            f"No stored access_token found at {token_path}.\n"
            f"1) Open login URL: {login_url(api_key)}\n"
            "2) Paste request_token into generate_and_store_access_token(request_token)\n"
        )
    kite = KiteConnect(api_key=api_key)
    kite.set_access_token(token)
    return kite


def validate_token(kite: KiteConnect) -> bool:
    try:
        kite.profile()
        return True
    except Exception:
        return False

def ensure_kite(token_path: Path = DEFAULT_TOKEN_PATH) -> KiteConnect:
    """
    Returns an authenticated KiteConnect client.
    If token is missing/expired, prints login URL and raises with instructions.
    """
    kite = None
    try:
        kite = get_kite(token_path)
        if validate_token(kite):
            return kite
    except Exception:
        pass

    # Token missing or expired
    url = login_url()
    raise RuntimeError(
        "Access token missing/expired.\n"
        f"1) Open this login URL:\n{url}\n"
        "2) After login, copy request_token from the redirected URL\n"
        "3) Run: generate_and_store_access_token('<request_token>')\n"
    )
