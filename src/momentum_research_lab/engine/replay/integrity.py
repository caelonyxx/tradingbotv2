"""Small, explicit checksum helpers shared by replay persistence boundaries."""

from __future__ import annotations

import hashlib
import hmac


def sha256_bytes(content: bytes) -> str:
    if not isinstance(content, bytes):
        raise TypeError("integrity input must be bytes")
    return hashlib.sha256(content).hexdigest()


def verify_sha256(content: bytes, expected: str) -> bool:
    if len(expected) != 64 or any(char not in "0123456789abcdef" for char in expected):
        return False
    return hmac.compare_digest(sha256_bytes(content), expected)
