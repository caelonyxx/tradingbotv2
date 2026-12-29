"""Fill identity ledger for duplicate and conflicting execution reports."""

from __future__ import annotations

from hashlib import sha256

from momentum_research_lab.domain.orders import Fill
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


class FillIdempotencyLedger:
    def __init__(self) -> None:
        self._digests: dict[str, str] = {}

    def register(self, fill: Fill) -> bool:
        """Return False for an exact duplicate; reject conflicting fill-ID reuse."""
        key = str(fill.fill_id)
        digest = sha256(canonical_json_bytes(fill)).hexdigest()
        prior = self._digests.get(key)
        if prior is not None:
            if prior != digest:
                raise ValueError("fill ID was reused with conflicting content")
            return False
        self._digests[key] = digest
        return True

    @property
    def entries(self) -> tuple[tuple[str, str], ...]:
        return tuple(sorted(self._digests.items()))

    @classmethod
    def restore(cls, entries: tuple[tuple[str, str], ...]) -> FillIdempotencyLedger:
        ledger = cls()
        keys = tuple(item[0] for item in entries)
        if len(keys) != len(set(keys)):
            raise ValueError("fill idempotency snapshot contains duplicate IDs")
        for key, digest in entries:
            if not key or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise ValueError("fill idempotency snapshot contains invalid identity")
            ledger._digests[key] = digest
        return ledger
