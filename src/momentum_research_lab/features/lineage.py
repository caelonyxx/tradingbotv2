"""Deterministic feature input lineage."""

from dataclasses import dataclass
from hashlib import sha256

from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


@dataclass(frozen=True, slots=True)
class FeatureLineage:
    source_event_id: str
    dataset_id: str
    dataset_revision_id: str
    source_record_id: str
    dependency_result_ids: tuple[str, ...]
    input_record_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for name in ("source_event_id", "dataset_id", "dataset_revision_id", "source_record_id"):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must be nonempty")
        if not self.input_record_ids:
            object.__setattr__(self, "input_record_ids", (self.source_record_id,))
        if len(set(self.input_record_ids)) != len(self.input_record_ids):
            raise ValueError("input record IDs must be unique")
        if any(not item for item in self.input_record_ids):
            raise ValueError("input record IDs must be nonempty")
        if self.input_record_ids[-1] != self.source_record_id:
            raise ValueError("current source record must be last in input lineage")
        if len(set(self.dependency_result_ids)) != len(self.dependency_result_ids):
            raise ValueError("dependency result IDs must be unique")
        if any(not item for item in self.dependency_result_ids):
            raise ValueError("dependency result IDs must be nonempty")

    @property
    def digest(self) -> str:
        return sha256(canonical_json_bytes(self)).hexdigest()
