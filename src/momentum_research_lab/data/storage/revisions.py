"""Content-aware dataset revision identity and comparison."""

from __future__ import annotations

from dataclasses import dataclass

from momentum_research_lab.domain.identifiers import DatasetRevisionId
from momentum_research_lab.infrastructure.hashing import sha256_bytes
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


@dataclass(frozen=True, slots=True)
class RevisionInputs:
    source_hashes: tuple[str, ...]
    parser_version: str
    validator_version: str
    adapter_version: str
    normalization_config_hash: str
    storage_schema_version: int

    def __post_init__(self) -> None:
        if not self.source_hashes or any(len(item) != 64 for item in self.source_hashes):
            raise ValueError("revision identity requires SHA-256 source hashes")
        if any(
            not value.strip()
            for value in (
                self.parser_version,
                self.validator_version,
                self.adapter_version,
                self.normalization_config_hash,
            )
        ):
            raise ValueError("revision identity versions and config hash must be nonempty")
        if self.storage_schema_version < 1:
            raise ValueError("storage schema version must be positive")


def create_revision_id(inputs: RevisionInputs) -> DatasetRevisionId:
    """Return a stable revision ID covering every transformation input."""
    digest = sha256_bytes(canonical_json_bytes(inputs))
    return DatasetRevisionId(f"rev-{digest}")
