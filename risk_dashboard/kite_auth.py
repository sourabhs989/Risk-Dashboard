import os
import json
import threading
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Dict, Any

from kiteconnect import KiteConnect

from risk_dashboard.kite_callback_server import (
    get_callback_url as _callback_url,
    run_callback_server_once,
)

DEFAULT_TOKEN_PATH = Path.home() / ".kite" / "kite_token.json"
DEFAULT_CALLBACK_PORT = 8765
DEFAULT_CALLBACK_HOST = "127.0.0.1"

# Streamlit session: reuse validated client to avoid repeated kite.profile() (often multi-second per call).
_V2_KITE_CACHE_KEY = "_v2_kite_validated_client"


def clear_kite_client_cache() -> None:
    """Call on global Refresh or after auth failure so next ensure_kite() re-validates."""
    try:
        import streamlit as _st
        _st.session_state.pop(_V2_KITE_CACHE_KEY, None)
    except Exception:
        pass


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


# def get_env_credentials() -> tuple[str, str]:
#     api_key = os.getenv("KITE_API_KEY")
#     api_secret = os.getenv("KITE_API_SECRET")
#     if not api_key or not api_secret:
#         raise RuntimeError(
#             "Missing env vars. Set KITE_API_KEY and KITE_API_SECRET in your environment."
#         )
#     return api_key, api_secret

def get_env_credentials() -> tuple[str, str]:
    from risk_dashboard.bootstrap import load_env, require_env
    load_env()
    require_env("KITE_API_KEY", "KITE_API_SECRET")

    api_key = os.getenv("KITE_API_KEY")
    api_secret = os.getenv("KITE_API_SECRET")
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
    clear_kite_client_cache()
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


def get_callback_port() -> int:
    """Port for redirect callback. Env KITE_CALLBACK_PORT or default."""
    raw = os.getenv("KITE_CALLBACK_PORT", str(DEFAULT_CALLBACK_PORT)).strip()
    try:
        return int(raw)
    except ValueError:
        return DEFAULT_CALLBACK_PORT


def get_callback_host() -> str:
    """Host for redirect callback. Env KITE_CALLBACK_HOST or default (local)."""
    return os.getenv("KITE_CALLBACK_HOST", DEFAULT_CALLBACK_HOST).strip() or DEFAULT_CALLBACK_HOST


def get_redirect_uri() -> str:
    """Full redirect URL to configure in Kite app dashboard."""
    return _callback_url(get_callback_host(), get_callback_port())


def start_integrated_login_flow(
    token_path: Path = DEFAULT_TOKEN_PATH,
    open_browser: bool = True,
    timeout_seconds: float = 300.0,
) -> None:
    """
    Start redirect-based login: open browser to Kite login and run callback server in background.
    When user completes login, redirect is received, request_token is exchanged and stored.
    Returns immediately; token is written to token_path when callback is received.
    Does not block. For Streamlit/UI: call this then ask user to refresh when done.
    """
    host = get_callback_host()
    port = get_callback_port()

    def on_request_token(request_token: str) -> None:
        generate_and_store_access_token(request_token, token_path=token_path)

    def run_in_thread() -> None:
        run_callback_server_once(
            host=host,
            port=port,
            on_request_token=on_request_token,
            timeout_seconds=timeout_seconds,
        )

    th = threading.Thread(target=run_in_thread, daemon=True)
    th.start()

    if open_browser:
        try:
            url = login_url()
            webbrowser.open(url)
        except Exception:
            pass


def ensure_kite(token_path: Path = DEFAULT_TOKEN_PATH) -> KiteConnect:
    """
    Returns an authenticated KiteConnect client.
    If token is missing/expired, prints login URL and raises with instructions.

    In Streamlit, reuses the same client for the session after the first successful
    validate_token(profile) so repeated ensure_kite() calls do not each pay for
    another profile() round-trip (often several seconds). Core behavior unchanged:
    first call still validates; use clear_kite_client_cache() to force re-validation.
    """
    try:
        import streamlit as _st
        cached = _st.session_state.get(_V2_KITE_CACHE_KEY)
        if cached is not None:
            return cached
    except Exception:
        pass

    kite = None
    try:
        kite = get_kite(token_path)
        if validate_token(kite):
            try:
                import streamlit as _st
                _st.session_state[_V2_KITE_CACHE_KEY] = kite
            except Exception:
                pass
            return kite
    except Exception:
        pass

    clear_kite_client_cache()
    # Token missing or expired
    url = login_url()
    raise RuntimeError(
        "Access token missing/expired.\n"
        f"1) Open this login URL:\n{url}\n"
        "2) After login, copy request_token from the redirected URL\n"
        "3) Run: generate_and_store_access_token('<request_token>')\n"
    )
