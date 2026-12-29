"""Deterministic append-only evidence registry and immutable snapshots."""

from __future__ import annotations

from dataclasses import dataclass

from momentum_research_lab.infrastructure.hashing import sha256_bytes
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.verification.evidence import EvidenceRecord


def _record_order(record: EvidenceRecord) -> tuple[str, str, str, str, str]:
    return (
        record.chunk,
        record.subsystem,
        record.category.value,
        record.test_or_audit_id,
        record.evidence_id,
    )


@dataclass(frozen=True, slots=True)
class EvidenceSnapshot:
    """Content-addressed immutable snapshot of canonically ordered evidence."""

    records: tuple[EvidenceRecord, ...]
    snapshot_sha256: str

    def __post_init__(self) -> None:
        ids = tuple(record.evidence_id for record in self.records)
        if len(ids) != len(set(ids)):
            raise ValueError("evidence snapshot cannot contain duplicate identities")
        if self.records != tuple(sorted(self.records, key=_record_order)):
            raise ValueError("evidence snapshot records must be in canonical order")
        expected = sha256_bytes(canonical_json_bytes(self._payload()))
        if self.snapshot_sha256 != expected:
            raise ValueError("evidence snapshot digest does not match canonical content")

    def _payload(self) -> dict[str, object]:
        return {"schema_version": 1, "records": tuple(r.to_payload() for r in self.records)}

    def to_bytes(self) -> bytes:
        """Serialize the complete snapshot into canonical bytes."""
        return canonical_json_bytes(self._payload())


@dataclass(frozen=True, slots=True)
class EvidenceRegistry:
    """Append-only value object; every append returns a new registry."""

    records: tuple[EvidenceRecord, ...] = ()

    def __post_init__(self) -> None:
        ids = tuple(record.evidence_id for record in self.records)
        if len(ids) != len(set(ids)):
            raise ValueError("evidence registry cannot contain duplicate identities")
        if self.records != tuple(sorted(self.records, key=_record_order)):
            raise ValueError("evidence registry records must be in canonical order")

    def append(self, record: EvidenceRecord) -> EvidenceRegistry:
        """Append evidence; identical identity is idempotent, conflicts fail closed."""
        existing = next(
            (item for item in self.records if item.evidence_id == record.evidence_id),
            None,
        )
        if existing is not None:
            if existing.identity_payload() != record.identity_payload():
                raise ValueError("conflicting evidence content for an existing identity")
            return self
        return EvidenceRegistry(tuple(sorted((*self.records, record), key=_record_order)))

    def append_many(self, records: tuple[EvidenceRecord, ...]) -> EvidenceRegistry:
        """Append a batch atomically, returning no partial registry on conflict."""
        updated = self
        for record in records:
            updated = updated.append(record)
        return updated

    def snapshot(self) -> EvidenceSnapshot:
        """Freeze the current ordered registry and calculate its content digest."""
        payload = {
            "schema_version": 1,
            "records": tuple(record.to_payload() for record in self.records),
        }
        digest = sha256_bytes(canonical_json_bytes(payload))
        return EvidenceSnapshot(self.records, digest)
