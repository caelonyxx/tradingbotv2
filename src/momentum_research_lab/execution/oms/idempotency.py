"""Fill-level idempotency and conflicting-duplicate detection."""

from hashlib import sha256

from momentum_research_lab.domain.orders import Fill
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


class FillIdempotency:
    def __init__(self, digests: tuple[tuple[str, str], ...] = ()) -> None:
        self._digests = dict(digests)
        if len(self._digests) != len(digests):
            raise ValueError("duplicate fill identity in idempotency snapshot")

    @staticmethod
    def digest(fill: Fill) -> str:
        return sha256(canonical_json_bytes(fill)).hexdigest()

    def check(self, fill: Fill) -> bool:
        """Return True for an exact duplicate; conflicting reuse raises ValueError."""
        key = str(fill.fill_id)
        digest = self.digest(fill)
        prior = self._digests.get(key)
        if prior is None:
            return False
        if prior != digest:
            raise ValueError("fill ID was reused with conflicting content")
        return True

    def commit(self, fill: Fill) -> None:
        key = str(fill.fill_id)
        digest = self.digest(fill)
        prior = self._digests.get(key)
        if prior is not None and prior != digest:
            raise ValueError("fill ID was reused with conflicting content")
        self._digests[key] = digest

    def snapshot(self) -> tuple[tuple[str, str], ...]:
        return tuple(sorted(self._digests.items()))
