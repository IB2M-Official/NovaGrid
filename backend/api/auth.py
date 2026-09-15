"""
NovaGrid — B2B Authentication Layer
===================================
Enforces API key verification on /tasks/* endpoints using constant-time comparison
to mitigate timing side-channel attacks.
"""

import os
import hmac
from fastapi import HTTPException, Security, status
from fastapi.security.api_key import APIKeyHeader

API_KEY_NAME = "X-API-Key"
api_key_header = APIKeyHeader(name=API_KEY_NAME, auto_error=False)

# In production, keys can be fetched dynamically from PostgreSQL or Redis
VALID_API_KEYS = set(
    os.getenv("NOVAGRID_B2B_KEYS", "prod_b2b_secret_key_default,test_client_alpha").split(",")
)

async def verify_b2b_api_key(api_key: str = Security(api_key_header)) -> str:
    """
    FastAPI dependency validating the B2B client API key.
    
    Raises:
        HTTPException (401): Missing key.
        HTTPException (403): Invalid or unauthorized key.
    """
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing required authentication header: X-API-Key",
            headers={"WWW-Authenticate": "ApiKey"},
        )
    
    # Constant-time comparison across recognized keys
    is_valid = any(
        hmac.compare_digest(api_key.strip(), valid_key.strip())
        for valid_key in VALID_API_KEYS
    )

    if not is_valid:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or unauthorized API key.",
        )
    
    return api_key
