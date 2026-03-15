"""
Authentication Page

Simplified one-page authentication flow for Kite Connect.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st

st.set_page_config(page_title="Authentication - Risk Dashboard", layout="centered")
st.title("🔐 Kite Connect Authentication")

# Import after set_page_config so any import error still shows the title
try:
    from risk_dashboard.kite_auth import (
        generate_and_store_access_token,
        get_kite,
        get_redirect_uri,
        login_url,
        load_access_token,
        start_integrated_login_flow,
        validate_token,
        DEFAULT_TOKEN_PATH,
    )
except Exception as e:
    st.error(f"Could not load auth module: {e}")
    st.stop()

# Get login URL first so we can show link even if nothing else works
try:
    _kite_login_url = login_url()
except Exception as e:
    st.error(f"❌ Missing or invalid credentials: {e}")
    st.info("Add **KITE_API_KEY** and **KITE_API_SECRET** to your `.env` file in the project root, then refresh this page.")
    st.stop()

# --- Link to Kite login at the top ---
st.markdown("### 1. Open Kite login")
st.markdown(f"[**→ Open Kite login in your browser**]({_kite_login_url})")
st.caption("Log in with your Zerodha credentials and complete MFA. Then return here and use one of the options below.")
st.markdown("")

# Check if already authenticated
token_exists = load_access_token() is not None
if token_exists:
    try:
        kite = get_kite()
        if validate_token(kite):
            user_profile = kite.profile()
            st.success(f"✅ **Authenticated as:** {user_profile.get('user_name', 'N/A')}")
            st.info("You're already authenticated! You can use the dashboard now.")
            if st.button("🔄 Re-authenticate (if token expired)"):
                st.session_state.force_reauth = True
                st.rerun()
            st.stop()
    except Exception as e:
        st.warning(f"⚠️ Token exists but validation failed: {str(e)}")
        st.info("Please re-authenticate below.")

# --- One-click login (redirect callback) ---
st.markdown("### 2. One-click login (recommended)")
try:
    redirect_uri = get_redirect_uri()
    st.caption(f"Redirect URL (set this in your Kite app dashboard): `{redirect_uri}`")
except Exception:
    redirect_uri = "http://127.0.0.1:8765/callback"
    st.caption(f"Redirect URL (set in Kite app dashboard): `{redirect_uri}`")
if st.button("🚀 Start Kite login", type="primary", key="integrated_login_btn"):
    try:
        start_integrated_login_flow(token_path=DEFAULT_TOKEN_PATH, open_browser=True)
        st.success("Browser opened. Complete login with MFA, then click **Refresh** below.")
    except Exception as e:
        st.error(f"Could not start login: {e}")
st.markdown("After logging in, Kite will redirect to this app and your session will be saved. Then click **Refresh** to continue.")
if st.button("🔄 Refresh", key="auth_refresh_after_login"):
    st.rerun()

st.markdown("---")
st.markdown("### 3. Manual login (paste request token)")
st.markdown("**Login URL (same as above):**")
st.markdown(f"[{_kite_login_url}]({_kite_login_url})")
st.code(_kite_login_url, language=None)
st.markdown("""
**Instructions:**
1. Open the link above and log in
2. After login, you'll be redirected to a URL that contains `request_token=XXXXX`
3. Copy the `request_token` value and paste it below
""")

st.markdown("---")
st.markdown("**Paste request token below**")

# Helper function to extract token from URL
def extract_request_token(text: str) -> str:
    """Extract request_token from URL or return as-is if already extracted."""
    text = text.strip()
    
    # If it looks like a URL, extract the token
    if "request_token=" in text:
        try:
            # Extract from URL parameter
            parts = text.split("request_token=")
            if len(parts) > 1:
                token_part = parts[1].split("&")[0].split("?")[0]
                return token_part.strip()
        except Exception:
            pass
    
    # If it's just the token, return as-is
    return text

# Text input for request token (accepts both URL and token)
input_text = st.text_input(
    "Request Token or Full Redirect URL",
    placeholder="Paste the request_token OR the full redirect URL here",
    help="You can paste either just the token (e.g., 'abc123xyz') or the full URL (e.g., 'https://...?request_token=abc123xyz&...')",
    key="request_token_input",
)

# Auto-extract token if URL provided
request_token = None
if input_text:
    request_token = extract_request_token(input_text)
    if request_token != input_text:
        st.info(f"✅ Extracted token: `{request_token[:20]}...`")

if st.button("🔑 Authenticate", type="primary", use_container_width=True):
    if not input_text or not input_text.strip():
        st.error("❌ Please enter a request token or redirect URL")
    elif not request_token:
        st.error("❌ Could not extract request token. Please check your input.")
    else:
        try:
            with st.spinner("Authenticating..."):
                result = generate_and_store_access_token(request_token.strip())
            
            st.success("✅ **Authentication successful!**")
            st.json({
                "user_id": result.get("user_id"),
                "generated_at": result.get("generated_at_utc"),
            })
            
            st.info("🔄 **Refreshing page...** You can now use the dashboard!")
            st.balloons()
            
            # Auto-refresh after a moment
            import time
            time.sleep(2)
            st.rerun()
            
        except Exception as e:
            st.error(f"❌ **Authentication failed:** {str(e)}")
            st.info("""
            **Common issues:**
            - Request token might be expired (they expire quickly)
            - Request token might be incorrect
            - API credentials might be wrong
            
            **Solution:** Get a fresh request token by clicking the login link again.
            """)

st.markdown("---")
st.markdown("### 💡 Tips")

st.info("""
- **One-click login:** In your [Kite app dashboard](https://developers.kite.trade/), set **Redirect URL** to the value shown above (e.g. `http://127.0.0.1:8765/callback`). Then use "Start Kite login" — no copy/paste. If login never completes, ensure nothing else is using that port (or set `KITE_CALLBACK_PORT` in .env).
- **Request tokens expire quickly** - get a fresh one if authentication fails
- **Token is stored locally** at: `~/.kite/kite_token.json`
- **You need to authenticate daily** - Kite tokens expire at end of day
- **Keep your API credentials secure** - never commit them to git
""")
