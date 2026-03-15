# Quick Daily Authentication - Jupyter Notebook

## Setup (One-time)

Add this to a cell in your notebook:

```python
# Import the auth helper
import sys
from pathlib import Path
ROOT = Path.cwd()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from notebook_auth_helper import auth_kite
```

## Daily Authentication (2 Steps)

### Step 1: Get Login URL
```python
auth_kite.get_login_url()
```
- Opens login URL in output
- Open it in your browser and login
- Copy the `request_token` from redirect URL

### Step 2: Authenticate
```python
auth_kite.authenticate("paste_your_request_token_here")
```

## Check Status
```python
auth_kite.check_status()
```

## Complete Example

```python
# Check if already authenticated
if not auth_kite.check_status():
    # Get login URL
    auth_kite.get_login_url()
    
    # After login, authenticate (replace with your token)
    # auth_kite.authenticate("your_token_here")
```

That's it! 🎉
