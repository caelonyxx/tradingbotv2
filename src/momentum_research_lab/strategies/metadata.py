"""Immutable strategy metadata and required-feature declarations."""

from dataclasses import dataclass
from enum import StrEnum

from momentum_research_lab.domain.enums import MarketDataInterval
from momentum_research_lab.domain.identifiers import StrategyId
from momentum_research_lab.features.metadata import FeatureDependency


class StrategyDeterminism(StrEnum):
    DETERMINISTIC = "DETERMINISTIC"
    NON_DETERMINISTIC = "NON_DETERMINISTIC"


class StrategyAvailabilityPolicy(StrEnum):
    AFTER_ALL_REQUIRED_FEATURES = "AFTER_ALL_REQUIRED_FEATURES"


class StrategyMissingDataPolicy(StrEnum):
    RETURN_INVALID_DECISION = "RETURN_INVALID_DECISION"


@dataclass(frozen=True, slots=True)
class StrategyMetadata:
    strategy_id: StrategyId
    strategy_version: str
    strategy_name: str
    description: str
    required_features: tuple[FeatureDependency, ...]
    compatible_instrument_types: tuple[str, ...]
    allowed_intervals: tuple[MarketDataInterval, ...]
    allowed_quote_currencies: tuple[str, ...]
    availability_policy: StrategyAvailabilityPolicy
    missing_data_policy: StrategyMissingDataPolicy
    determinism: StrategyDeterminism

    def __post_init__(self) -> None:
        for name in ("strategy_version", "strategy_name", "description"):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must be nonempty")
        if not self.required_features:
            raise ValueError("strategy must declare required features")
        if len(set(self.required_features)) != len(self.required_features):
            raise ValueError("strategy required features must be unique")
        if not self.compatible_instrument_types or any(
            not value.strip() for value in self.compatible_instrument_types
        ):
            raise ValueError("compatible instrument types must be nonempty")
        if not self.allowed_intervals:
            raise ValueError("strategy must declare allowed intervals")
        if not self.allowed_quote_currencies or any(
            not value.strip() for value in self.allowed_quote_currencies
        ):
            raise ValueError("allowed quote currencies must be nonempty")
        if len(set(self.allowed_quote_currencies)) != len(self.allowed_quote_currencies):
            raise ValueError("allowed quote currencies must be unique")
