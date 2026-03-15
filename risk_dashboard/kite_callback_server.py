"""
Kite Connect redirect callback server.

Receives the OAuth redirect from Kite after user login, extracts request_token,
and invokes a callback (e.g. exchange for access_token and persist).
Designed so callback transport (host/port/server) is separate from auth core.
Local usage: bind to 127.0.0.1 and a configurable port.
Future hosted: same handler, different host/port via config.
"""
from __future__ import annotations

import logging
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Callable, Optional

logger = logging.getLogger(__name__)

DEFAULT_CALLBACK_PATH = "/callback"
SUCCESS_HTML = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Kite login</title></head>
<body style="font-family:sans-serif;max-width:480px;margin:2em auto;padding:1em;">
<h2>Login successful</h2>
<p>You can close this tab and return to the app.</p>
</body></html>
"""
ERROR_HTML = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Kite login</title></head>
<body style="font-family:sans-serif;max-width:480px;margin:2em auto;padding:1em;">
<h2>Callback error</h2>
<p>{message}</p>
</body></html>
"""


def _parse_request_token_from_path(path: str) -> Optional[str]:
    """Extract request_token from path (e.g. /callback?request_token=xxx&action=login)."""
    if "?" not in path:
        return None
    _, qs = path.split("?", 1)
    params = urllib.parse.parse_qs(qs)
    tokens = params.get("request_token") or params.get("request_token ")
    if not tokens or not isinstance(tokens, list):
        return None
    return (tokens[0] or "").strip() or None


def run_callback_server_once(
    host: str,
    port: int,
    on_request_token: Callable[[str], None],
    path: str = DEFAULT_CALLBACK_PATH,
    timeout_seconds: float = 300.0,
) -> Optional[str]:
    """
    Run HTTP server until one request with request_token is received, or timeout.

    Calls on_request_token(request_token) when a valid request is received.
    Returns the request_token if received, None on timeout or error.
    """
    received: list = []  # [request_token] when success
    server_holder: list = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            token = _parse_request_token_from_path(self.path)
            if token:
                try:
                    on_request_token(token)
                    received.append(token)
                    self._send_html(200, SUCCESS_HTML)
                except Exception as e:
                    logger.exception("Callback token exchange failed")
                    self._send_html(500, ERROR_HTML.format(message=str(e)))
            else:
                self._send_html(400, ERROR_HTML.format(message="Missing request_token in URL"))

        def _send_html(self, code: int, body: str):
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body.encode("utf-8"))))
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

        def log_message(self, format, *args):
            logger.debug("Callback server: %s", args[0] if args else format)

    def run_server():
        server = HTTPServer((host, port), Handler)
        server_holder.append(server)
        server.handle_request()

    th = threading.Thread(target=run_server, daemon=True)
    th.start()
    th.join(timeout=timeout_seconds)
    if server_holder:
        try:
            server_holder[0].server_close()
        except Exception:
            pass
    return received[0] if received else None


def get_callback_url(host: str, port: int, path: str = DEFAULT_CALLBACK_PATH) -> str:
    """Build the redirect URL to configure in Kite app dashboard."""
    base = f"http://{host}:{port}{path}"
    return base
