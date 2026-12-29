"""Immutable point-in-time strategy evaluation context."""

from dataclasses import dataclass

from momentum_research_lab.domain.enums import MarketDataInterval
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    InstrumentId,
    RunId,
    StrategyId,
    VenueId,
)
from momentum_research_lab.domain.primitives import Currency, TimestampNs
from momentum_research_lab.features.identifiers import FeatureId
from momentum_research_lab.features.results import FeatureResult


@dataclass(frozen=True, slots=True)
class StrategyContext:
    strategy_id: StrategyId
    strategy_version: str
    instrument_id: InstrumentId
    venue_id: VenueId
    interval: MarketDataInterval
    quote_currency: Currency
    instrument_type: str
    decision_ts_ns: TimestampNs
    eligible_execution_ts_ns: TimestampNs
    feature_results: tuple[FeatureResult, ...]
    dataset_id: DatasetId
    dataset_revision_id: DatasetRevisionId
    instrument_metadata_revision: str
    universe_revision: str
    configuration_hash: str
    run_id: RunId
    causation_event_id: str

    def __post_init__(self) -> None:
        if not self.strategy_version.strip() or not self.instrument_type.strip():
            raise ValueError("strategy version and instrument type must be nonempty")
        if self.eligible_execution_ts_ns.value < self.decision_ts_ns.value:
            raise ValueError("execution eligibility cannot precede decision availability")
        if not self.feature_results:
            raise ValueError("strategy context must contain feature results")
        if len(self.configuration_hash) != 64 or any(
            char not in "0123456789abcdef" for char in self.configuration_hash
        ):
            raise ValueError("configuration_hash must be lowercase SHA-256")
        for name in ("instrument_metadata_revision", "universe_revision", "causation_event_id"):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must be nonempty")
        keys = [(item.feature_id, item.feature_version) for item in self.feature_results]
        if len(keys) != len(set(keys)):
            raise ValueError("strategy context contains duplicate feature results")
        if keys != sorted(keys, key=lambda item: (str(item[0]), item[1])):
            raise ValueError("strategy context feature results must be canonically ordered")
        for result in self.feature_results:
            if result.instrument_id != self.instrument_id or result.venue_id != self.venue_id:
                raise ValueError("strategy feature instrument/venue mismatch")
            if result.interval is not self.interval:
                raise ValueError("strategy feature interval mismatch")
            if result.dataset_id != self.dataset_id:
                raise ValueError("strategy feature dataset mismatch")
            if result.dataset_revision_id != self.dataset_revision_id:
                raise ValueError("strategy feature revision mismatch")
            if result.observation_ts_ns.value > self.decision_ts_ns.value:
                raise ValueError("strategy context contains a future observation")
            if result.available_at_ns.value > self.decision_ts_ns.value:
                raise ValueError("strategy decision precedes required feature availability")

    def feature_result(
        self, feature_id: FeatureId, feature_version: str
    ) -> FeatureResult | None:
        for result in self.feature_results:
            if result.feature_id == feature_id and result.feature_version == feature_version:
                return result
        return None
