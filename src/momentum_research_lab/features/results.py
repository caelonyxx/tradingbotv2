"""Immutable, typed feature results with deterministic content identity."""

from __future__ import annotations

import math
from dataclasses import dataclass
from hashlib import sha256

from momentum_research_lab.domain.enums import MarketDataInterval
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    InstrumentId,
    VenueId,
)
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.features.identifiers import FeatureId
from momentum_research_lab.features.metadata import FeatureValueType
from momentum_research_lab.features.validity import FeatureValidity
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes

FeatureValue = float | int | bool | str | None


@dataclass(frozen=True, slots=True)
class FeatureResult:
    feature_result_id: str
    feature_id: FeatureId
    feature_version: str
    instrument_id: InstrumentId
    venue_id: VenueId
    interval: MarketDataInterval
    observation_ts_ns: TimestampNs
    available_at_ns: TimestampNs
    computed_at_ns: TimestampNs
    value: FeatureValue
    value_type: FeatureValueType
    unit: str
    validity: FeatureValidity
    parameter_hash: str
    configuration_hash: str
    numerical_policy_version: str
    implementation_version: str
    dataset_id: DatasetId
    dataset_revision_id: DatasetRevisionId
    lineage_digest: str
    input_count: int
    warmup_required: int
    warmup_observed: int
    exact_sign: int | None = None

    def __post_init__(self) -> None:
        if len(self.feature_result_id) != 64 or any(
            char not in "0123456789abcdef" for char in self.feature_result_id
        ):
            raise ValueError("feature_result_id must be a lowercase SHA-256 digest")
        if self.available_at_ns.value < self.observation_ts_ns.value:
            raise ValueError("feature availability cannot precede its observation")
        if self.computed_at_ns.value < self.available_at_ns.value:
            raise ValueError("feature cannot be computed before its inputs are available")
        for name in ("parameter_hash", "configuration_hash", "lineage_digest"):
            digest = getattr(self, name)
            if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
                raise ValueError(f"{name} must be a lowercase SHA-256 digest")
        if self.validity.is_valid:
            if self.value is None:
                raise ValueError("valid feature result must contain a value")
            if self.value_type is FeatureValueType.NUMERIC:
                if isinstance(self.value, bool) or not isinstance(self.value, (int, float)):
                    raise ValueError("numeric feature result must be a number")
                if isinstance(self.value, float) and not math.isfinite(self.value):
                    raise ValueError("valid numeric feature value must be finite")
            elif self.value_type is FeatureValueType.INTEGER:
                if isinstance(self.value, bool) or not isinstance(self.value, int):
                    raise ValueError("integer feature result must be an integer")
            elif self.value_type is FeatureValueType.BOOLEAN and not isinstance(self.value, bool):
                raise ValueError("boolean feature result must be boolean")
            elif self.value_type is FeatureValueType.CATEGORICAL and not isinstance(
                self.value, str
            ):
                raise ValueError("categorical feature result must be text")
        elif self.value is not None:
            raise ValueError("invalid feature result must not contain a substitute value")
        if self.exact_sign is not None:
            if isinstance(self.exact_sign, bool) or self.exact_sign not in (-1, 0, 1):
                raise ValueError("exact_sign must be -1, 0, 1 or None")
            if not self.validity.is_valid or self.value_type is not FeatureValueType.NUMERIC:
                raise ValueError("exact_sign is only valid on a valid numeric feature result")
        if self.input_count < 0 or self.warmup_required < 0 or self.warmup_observed < 0:
            raise ValueError("feature counts must be nonnegative")
        if not all(
            (
                self.unit,
                self.feature_version,
                self.implementation_version,
                self.numerical_policy_version,
            )
        ):
            raise ValueError("feature result metadata must be nonempty")

    @classmethod
    def create(cls, **fields: object) -> FeatureResult:
        payload = dict(fields)
        payload.pop("feature_result_id", None)
        payload.setdefault("exact_sign", None)
        digest = sha256(canonical_json_bytes(payload)).hexdigest()
        return cls(feature_result_id=digest, **payload)  # type: ignore[arg-type]
