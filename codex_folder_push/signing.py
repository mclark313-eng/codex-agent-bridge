"""HMAC-SHA256 signatures for the webhook body.

The signature is computed over the exact bytes that are posted. Verifiers
must use the raw request body and must not parse and re-encode the JSON.
"""

from __future__ import annotations

import hashlib
import hmac


def sign_body(secret: bytes, body: bytes) -> str:
    """Return a GitHub-style X-Hub-Signature-256 value, ``sha256=<hex>``."""
    if not isinstance(secret, (bytes, bytearray)) or not secret:
        raise ValueError("secret must be non-empty bytes")
    if not isinstance(body, (bytes, bytearray)):
        raise ValueError("body must be bytes")
    digest = hmac.new(bytes(secret), bytes(body), hashlib.sha256).hexdigest()
    return "sha256=" + digest


def verify_signature(secret: bytes, body: bytes, header: str) -> bool:
    """Return True when ``header`` matches the signature of ``body``."""
    if not isinstance(header, str):
        return False
    try:
        expected = sign_body(secret, body)
    except ValueError:
        return False
    return hmac.compare_digest(expected, header.strip())
