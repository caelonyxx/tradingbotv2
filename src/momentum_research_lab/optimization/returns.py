"""Causal adapters for accepted Stage 5 daily return features."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from momentum_research_lab.domain.enums import MarketDataInterval
from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.features.metadata import FeatureValueType
from momentum_research_lab.features.results import FeatureResult


class ReturnConvention(StrEnum):
    SIMPLE = "SIMPLE"
    LOGARITHMIC = "LOGARITHMIC"


@dataclass(frozen=True, slots=True)
class ReturnObservation:
    """One immutable return feature result with original quality and lineage metadata."""

    feature_result: FeatureResult
    convention: ReturnConvention

    def __post_init__(self) -> None:
        expected = {
            ReturnConvention.SIMPLE: ("price.simple_return.1d", "decimal_return"),
            ReturnConvention.LOGARITHMIC: ("price.log_return.1d", "log_return"),
        }
        feature_id, unit = expected[self.convention]
        if str(self.feature_result.feature_id) != feature_id:
            raise ValueError("feature ID does not match the declared return convention")
        if self.feature_result.unit != unit:
            raise ValueError("feature unit does not match the declared return convention")
        if self.feature_result.value_type is not FeatureValueType.NUMERIC:
            raise ValueError("return feature must have NUMERIC value type")
        if self.feature_result.interval is not MarketDataInterval.ONE_DAY:
            raise ValueError("initial covariance estimator requires daily return observations")

    @classmethod
    def from_feature_result(cls, result: FeatureResult) -> ReturnObservation:
        """Adapt only the two accepted Stage 5 daily return features."""
        feature_id = str(result.feature_id)
        if feature_id == "price.simple_return.1d":
            convention = ReturnConvention.SIMPLE
        elif feature_id == "price.log_return.1d":
            convention = ReturnConvention.LOGARITHMIC
        else:
            raise ValueError(f"unsupported Stage 5 return feature: {feature_id}")
        return cls(result, convention)

    @property
    def instrument_id(self) -> InstrumentId:
        return self.feature_result.instrument_id

    @property
    def observation_timestamp(self) -> TimestampNs:
        return self.feature_result.observation_ts_ns

    @property
    def available_at(self) -> TimestampNs:
        return self.feature_result.available_at_ns

    @property
    def computed_at(self) -> TimestampNs:
        return self.feature_result.computed_at_ns

    @property
    def value(self) -> float | None:
        if not self.feature_result.validity.is_valid:
            return None
        value = self.feature_result.value
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("valid return feature must contain a numeric value")
        return float(value)

    @property
    def feature_result_id(self) -> str:
        return self.feature_result.feature_result_id

    @property
    def lineage_digest(self) -> str:
        return self.feature_result.lineage_digest
