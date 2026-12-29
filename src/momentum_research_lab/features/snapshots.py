"""Feature-state snapshots composed from explicit Stage 4 operator snapshots."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256

from momentum_research_lab.computation.snapshots.operator_snapshot import OperatorSnapshot
from momentum_research_lab.features.identifiers import FeatureId
from momentum_research_lab.features.validity import FeatureValidityStatus
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


@dataclass(frozen=True, slots=True)
class FeatureSnapshot:
    schema_version: int
    feature_id: FeatureId
    feature_version: str
    instrument_id: str
    dataset_revision_id: str
    parameter_hash: str
    implementation_version: str
    configuration_hash: str
    numerical_policy_version: str
    last_processed_event_id: str
    last_observation_ts_ns: int
    validity_status: FeatureValidityStatus
    operator_snapshots: tuple[OperatorSnapshot, ...]
    scalar_state: tuple[tuple[str, str | int | float | bool | None], ...]
    state_digest: str

    @classmethod
    def create(
        cls,
        *,
        feature_id: FeatureId,
        feature_version: str,
        instrument_id: str,
        dataset_revision_id: str,
        parameter_hash: str,
        implementation_version: str,
        configuration_hash: str,
        numerical_policy_version: str,
        last_processed_event_id: str,
        last_observation_ts_ns: int,
        validity_status: FeatureValidityStatus,
        operator_snapshots: tuple[OperatorSnapshot, ...],
        scalar_state: tuple[tuple[str, str | int | float | bool | None], ...] = (),
    ) -> FeatureSnapshot:
        payload = {
            "schema_version": 1,
            "feature_id": feature_id,
            "feature_version": feature_version,
            "instrument_id": instrument_id,
            "dataset_revision_id": dataset_revision_id,
            "parameter_hash": parameter_hash,
            "implementation_version": implementation_version,
            "configuration_hash": configuration_hash,
            "numerical_policy_version": numerical_policy_version,
            "last_processed_event_id": last_processed_event_id,
            "last_observation_ts_ns": last_observation_ts_ns,
            "validity_status": validity_status,
            "operator_snapshots": operator_snapshots,
            "scalar_state": scalar_state,
        }
        return cls(
            schema_version=1,
            feature_id=feature_id,
            feature_version=feature_version,
            instrument_id=instrument_id,
            dataset_revision_id=dataset_revision_id,
            parameter_hash=parameter_hash,
            implementation_version=implementation_version,
            configuration_hash=configuration_hash,
            numerical_policy_version=numerical_policy_version,
            last_processed_event_id=last_processed_event_id,
            last_observation_ts_ns=last_observation_ts_ns,
            validity_status=validity_status,
            operator_snapshots=operator_snapshots,
            scalar_state=scalar_state,
            state_digest=sha256(canonical_json_bytes(payload)).hexdigest(),
        )

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise ValueError("unsupported feature snapshot schema")
        for name in (
            "feature_version",
            "instrument_id",
            "dataset_revision_id",
            "implementation_version",
            "numerical_policy_version",
            "last_processed_event_id",
        ):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must be nonempty")
        if len(self.configuration_hash) != 64 or any(
            char not in "0123456789abcdef" for char in self.configuration_hash
        ):
            raise ValueError("configuration_hash must be lowercase SHA-256")
        if self.last_observation_ts_ns < 0:
            raise ValueError("last observation timestamp must be nonnegative")
        if any(
            len(value) != 64 or any(char not in "0123456789abcdef" for char in value)
            for value in (self.parameter_hash, self.state_digest)
        ):
            raise ValueError("snapshot digests must be lowercase SHA-256")
        payload = {
            "schema_version": self.schema_version,
            "feature_id": self.feature_id,
            "feature_version": self.feature_version,
            "instrument_id": self.instrument_id,
            "dataset_revision_id": self.dataset_revision_id,
            "parameter_hash": self.parameter_hash,
            "implementation_version": self.implementation_version,
            "configuration_hash": self.configuration_hash,
            "numerical_policy_version": self.numerical_policy_version,
            "last_processed_event_id": self.last_processed_event_id,
            "last_observation_ts_ns": self.last_observation_ts_ns,
            "validity_status": self.validity_status,
            "operator_snapshots": self.operator_snapshots,
            "scalar_state": self.scalar_state,
        }
        if sha256(canonical_json_bytes(payload)).hexdigest() != self.state_digest:
            raise ValueError("feature snapshot digest mismatch")
