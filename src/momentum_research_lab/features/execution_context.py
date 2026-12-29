"""Immutable feature execution context and canonical observation wrapper."""

from dataclasses import dataclass

from momentum_research_lab.domain.enums import MarketDataInterval
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    EventId,
    InstrumentId,
    RunId,
    VenueId,
)
from momentum_research_lab.domain.market_data import DailyBar
from momentum_research_lab.domain.primitives import TimestampNs


@dataclass(frozen=True, slots=True)
class FeatureContext:
    instrument_id: InstrumentId
    venue_id: VenueId
    interval: MarketDataInterval
    observation_ts_ns: TimestampNs
    available_at_ns: TimestampNs
    dataset_id: DatasetId
    dataset_revision_id: DatasetRevisionId
    run_id: RunId
    event_id: EventId
    configuration_hash: str
    feature_version: str
    parameter_hash: str
    numerical_policy_version: str
    strict_pit_mode: bool

    def __post_init__(self) -> None:
        if self.available_at_ns.value < self.observation_ts_ns.value:
            raise ValueError("feature cannot be available before its observation boundary")
        for name in ("configuration_hash", "parameter_hash"):
            value = getattr(self, name)
            if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
                raise ValueError(f"{name} must be a lowercase SHA-256 digest")
        if not self.feature_version.strip() or not self.numerical_policy_version.strip():
            raise ValueError("feature and numerical policy versions must be nonempty")


@dataclass(frozen=True, slots=True)
class FeatureObservation:
    bar: DailyBar
    context: FeatureContext
    source_record_id: str

    def __post_init__(self) -> None:
        if not self.source_record_id.strip():
            raise ValueError("source_record_id must be nonempty")
        if self.bar.instrument_id != self.context.instrument_id:
            raise ValueError("bar instrument does not match feature context")
        if self.bar.venue_id != self.context.venue_id:
            raise ValueError("bar venue does not match feature context")
        if self.bar.interval != self.context.interval:
            raise ValueError("bar interval does not match feature context")
        if self.bar.bar_end_ns != self.context.observation_ts_ns:
            raise ValueError("bar end does not match feature observation timestamp")
        if self.bar.available_at_ns != self.context.available_at_ns:
            raise ValueError("bar availability does not match feature context")
