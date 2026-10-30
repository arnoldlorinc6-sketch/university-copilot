from __future__ import annotations

import hashlib
import hmac
import secrets


def new_opaque_secret() -> str:
    """Return at least 256 bits of URL-safe entropy."""
    return secrets.token_urlsafe(32)


def secret_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hash_matches(value: str, expected_hash: str) -> bool:
    return hmac.compare_digest(secret_hash(value), expected_hash)

