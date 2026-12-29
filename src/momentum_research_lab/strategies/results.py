"""Immutable strategy decisions with deterministic content identity."""

from __future__ import annotations

import math
from dataclasses import dataclass, fields
from hashlib import sha256

from momentum_research_lab.domain.enums import SignalDirection
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    InstrumentId,
    StrategyId,
    VenueId,
)
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.domain.signals import StrategySignal
from momentum_research_lab.features.validity import FeatureValidityStatus
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


@dataclass(frozen=True, slots=True)
class StrategyDecision:
    decision_id: str
    strategy_id: StrategyId
    strategy_version: str
    instrument_id: InstrumentId
    venue_id: VenueId
    decision_ts_ns: TimestampNs
    eligible_execution_ts_ns: TimestampNs
    signal: StrategySignal | None
    momentum_value: float | None
    exact_sign: int | None
    validity_status: FeatureValidityStatus
    validity_reason_code: str | None
    validity_reason: str | None
    decision_reason: str
    feature_result_id: str
    dataset_id: DatasetId
    dataset_revision_id: DatasetRevisionId
    instrument_metadata_revision: str
    universe_revision: str
    parameter_hash: str
    configuration_hash: str
    causation_event_id: str

    def __post_init__(self) -> None:
        if len(self.decision_id) != 64 or any(
            char not in "0123456789abcdef" for char in self.decision_id
        ):
            raise ValueError("decision_id must be lowercase SHA-256")
        if self.eligible_execution_ts_ns.value < self.decision_ts_ns.value:
            raise ValueError("execution eligibility cannot precede decision time")
        if not self.strategy_version.strip() or not self.decision_reason.strip():
            raise ValueError("strategy version and decision reason must be nonempty")
        for name in ("feature_result_id", "parameter_hash", "configuration_hash"):
            value = getattr(self, name)
            if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
                raise ValueError(f"{name} must be lowercase SHA-256")
        for name in ("instrument_metadata_revision", "universe_revision", "causation_event_id"):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must be nonempty")
        if self.validity_status is FeatureValidityStatus.VALID:
            if self.signal is None or not self.signal.valid:
                raise ValueError("valid decision requires a valid domain StrategySignal")
            if self.momentum_value is None or not math.isfinite(self.momentum_value):
                raise ValueError("valid decision requires a finite momentum value")
            if isinstance(self.exact_sign, bool) or self.exact_sign not in (-1, 0, 1):
                raise ValueError("valid decision requires an exact Decimal sign")
            expected = SignalDirection.LONG if self.exact_sign == 1 else SignalDirection.FLAT
            if self.signal.signal_direction is not expected:
                raise ValueError("strategy signal direction disagrees with exact Decimal sign")
            if (
                self.signal.strategy_id != self.strategy_id
                or self.signal.strategy_version != self.strategy_version
                or self.signal.instrument_id != self.instrument_id
                or self.signal.decision_ts_ns != self.decision_ts_ns
            ):
                raise ValueError("domain StrategySignal identity mismatch")
            if self.validity_reason_code is not None or self.validity_reason is not None:
                raise ValueError("valid decision cannot carry an invalidity reason")
        else:
            if (
                self.signal is not None
                or self.momentum_value is not None
                or self.exact_sign is not None
            ):
                raise ValueError(
                    "invalid decision cannot be represented as FLAT or a numeric signal"
                )
            if not self.validity_reason_code or not self.validity_reason:
                raise ValueError("invalid decision requires a structured reason")
        payload = {
            item.name: getattr(self, item.name)
            for item in fields(self)
            if item.name != "decision_id"
        }
        expected_id = sha256(canonical_json_bytes(payload)).hexdigest()
        if self.decision_id != expected_id:
            raise ValueError("strategy decision content digest mismatch")

    @classmethod
    def create(cls, **fields_value: object) -> StrategyDecision:
        payload = dict(fields_value)
        payload.pop("decision_id", None)
        decision_id = sha256(canonical_json_bytes(payload)).hexdigest()
        return cls(decision_id=decision_id, **payload)  # type: ignore[arg-type]

    @property
    def signal_direction(self) -> SignalDirection | None:
        return None if self.signal is None else self.signal.signal_direction

    @property
    def is_valid(self) -> bool:
        return self.validity_status is FeatureValidityStatus.VALID
