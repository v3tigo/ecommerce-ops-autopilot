"""Shopify-style webhook HMAC verification.

Shopify signs the *raw* request body with the app's shared secret using
HMAC-SHA256 and sends it base64-encoded in ``X-Shopify-Hmac-Sha256``.
Verification must run on the raw bytes, before JSON parsing/re-serialising,
and use a constant-time comparison.
"""
from __future__ import annotations

import base64
import hashlib
import hmac


def compute_signature(raw_body: bytes, secret: str) -> str:
    """Return the base64 HMAC-SHA256 signature for ``raw_body``."""
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def verify_webhook(raw_body: bytes, signature_header: str | None, secret: str) -> bool:
    """Constant-time check of a webhook signature. Fails closed."""
    if not signature_header or not secret:
        return False
    expected = compute_signature(raw_body, secret)
    return hmac.compare_digest(expected, signature_header.strip())
