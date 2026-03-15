"""
Quick authentication helper for Jupyter notebooks.

Usage in notebook:
    from notebook_auth_helper import auth_kite
    
    # Step 1: Get login URL
    url = auth_kite.get_login_url()
    print(f"Login here: {url}")
    
    # Step 2: After login, paste the request_token
    auth_kite.authenticate("your_request_token_here")
"""
import sys
from pathlib import Path

# Add project root to path
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from risk_dashboard.kite_auth import (
    generate_and_store_access_token,
    login_url,
    get_kite,
    validate_token,
    load_access_token,
)


class KiteAuthHelper:
    """Simple helper for Kite authentication in notebooks."""
    
    def get_login_url(self):
        """Get the login URL. Open this in your browser."""
        url = login_url()
        print(f"🔗 Login URL: {url}")
        print("\n📋 Steps:")
        print("1. Open the URL above in your browser")
        print("2. Login with Zerodha credentials")
        print("3. Copy the request_token from the redirect URL")
        print("4. Run: auth_kite.authenticate('your_token_here')")
        return url
    
    def authenticate(self, request_token: str):
        """Authenticate using request_token. Returns success status."""
        try:
            result = generate_and_store_access_token(request_token.strip())
            print("✅ Authentication successful!")
            print(f"   User ID: {result.get('user_id', 'N/A')}")
            print(f"   Generated at: {result.get('generated_at_utc', 'N/A')}")
            return True
        except Exception as e:
            print(f"❌ Authentication failed: {str(e)}")
            return False
    
    def check_status(self):
        """Check if already authenticated."""
        token = load_access_token()
        if not token:
            print("❌ No token found. Run auth_kite.get_login_url() to start.")
            return False
        
        try:
            kite = get_kite()
            if validate_token(kite):
                profile = kite.profile()
                print(f"✅ Authenticated as: {profile.get('user_name', 'N/A')}")
                return True
            else:
                print("⚠️ Token exists but is invalid. Re-authenticate needed.")
                return False
        except Exception as e:
            print(f"⚠️ Token check failed: {str(e)}")
            return False


# Create singleton instance
auth_kite = KiteAuthHelper()
