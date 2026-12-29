"""Typed feature protocol and state snapshot contract."""

import math
from dataclasses import dataclass
from typing import Protocol

from momentum_research_lab.computation.snapshots.operator_snapshot import OperatorSnapshot
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.features.execution_context import FeatureObservation
from momentum_research_lab.features.metadata import FeatureMetadata
from momentum_research_lab.features.results import FeatureResult
from momentum_research_lab.features.validity import FeatureValidity


@dataclass(frozen=True, slots=True)
class FeatureStateSnapshot:
    schema_version: int
    operator_snapshots: tuple[OperatorSnapshot, ...]
    scalar_state: tuple[tuple[str, str | int | float | bool | None], ...] = ()

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise ValueError("unsupported feature state snapshot schema")
        keys = [item[0] for item in self.scalar_state]
        if any(not key for key in keys) or len(keys) != len(set(keys)):
            raise ValueError("feature scalar state keys must be unique and nonempty")
        if any(
            isinstance(value, float) and not math.isfinite(value) for _, value in self.scalar_state
        ):
            raise ValueError("feature scalar state values must be finite")


class FeatureState(Protocol):
    """Per-instrument mutable state with a versioned, restorable snapshot."""

    def snapshot(self) -> FeatureStateSnapshot: ...


@dataclass(frozen=True, slots=True)
class FeatureComputation:
    value: float | int | bool | str | None
    validity: FeatureValidity
    input_count: int
    warmup_required: int
    warmup_observed: int
    state: FeatureState | None
    exact_sign: int | None = None
    available_at_ns: TimestampNs | None = None
    input_record_ids: tuple[str, ...] = ()
    dependency_result_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.input_count < 0 or self.warmup_required < 0 or self.warmup_observed < 0:
            raise ValueError("feature computation counts must be nonnegative")
        if self.warmup_observed > self.warmup_required:
            raise ValueError("feature warm-up observed count cannot exceed requirement")
        if self.validity.is_valid and self.value is None:
            raise ValueError("valid feature computation must contain a value")
        if not self.validity.is_valid and self.value is not None:
            raise ValueError("invalid feature computation cannot contain a substitute value")
        if isinstance(self.value, float) and not math.isfinite(self.value):
            raise ValueError("feature computation value must be finite")
        if self.exact_sign is not None and (
            isinstance(self.exact_sign, bool) or self.exact_sign not in {-1, 0, 1}
        ):
            raise ValueError("feature exact sign must be -1, 0, 1 or None")
        for values, label in (
            (self.input_record_ids, "input record IDs"),
            (self.dependency_result_ids, "dependency result IDs"),
        ):
            if len(values) != len(set(values)) or any(not item for item in values):
                raise ValueError(f"feature {label} must be unique and nonempty")


class Feature(Protocol):
    """Immutable feature definition; all mutable history belongs in FeatureState.

    Implementations must not keep instrument-specific state on the feature object.
    """

    metadata: FeatureMetadata
    implementation_version: str
    reference_id: str

    def initialize(self, observation: FeatureObservation) -> FeatureState | None: ...

    def update(
        self,
        observation: FeatureObservation,
        dependencies: tuple[FeatureResult, ...],
        state: FeatureState | None,
    ) -> FeatureComputation: ...

    def restore_state(self, snapshot: FeatureStateSnapshot) -> FeatureState: ...
