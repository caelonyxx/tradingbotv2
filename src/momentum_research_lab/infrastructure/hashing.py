"""Stable SHA-256 digests for bytes, files and canonical domain values."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from momentum_research_lab.infrastructure.errors import InfrastructureError
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


def sha256_bytes(data: bytes) -> str:
    """Return the lowercase SHA-256 digest of exact input bytes."""
    if not isinstance(data, bytes):
        raise TypeError("data must be bytes")
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path, *, chunk_size: int = 1024 * 1024) -> str:
    """Hash a file incrementally without loading it entirely into memory."""
    if isinstance(chunk_size, bool) or not isinstance(chunk_size, int) or chunk_size <= 0:
        raise ValueError("chunk_size must be a positive integer")
    source = Path(path)
    digest = hashlib.sha256()
    try:
        with source.open("rb") as stream:
            while chunk := stream.read(chunk_size):
                digest.update(chunk)
    except OSError as exc:
        raise InfrastructureError(
            "unable to hash file content",
            context={"path": str(source), "error": str(exc)},
        ) from exc
    return digest.hexdigest()


def sha256_canonical(value: Any) -> str:
    """Hash the canonical JSON representation of a supported value."""
    return sha256_bytes(canonical_json_bytes(value))


def sha256_metadata(value: Any) -> str:
    """Return a stable digest for serializable software or run metadata."""
    return sha256_canonical(value)
