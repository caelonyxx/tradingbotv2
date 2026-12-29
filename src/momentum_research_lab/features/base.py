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
