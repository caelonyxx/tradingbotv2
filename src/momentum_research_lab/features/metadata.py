"""Immutable feature metadata and dependency declarations."""

from dataclasses import dataclass
from enum import StrEnum

from momentum_research_lab.features.identifiers import FeatureId


class FeatureValueType(StrEnum):
    NUMERIC = "NUMERIC"
    INTEGER = "INTEGER"
    BOOLEAN = "BOOLEAN"
    CATEGORICAL = "CATEGORICAL"


class FeatureCategory(StrEnum):
    PRICE = "PRICE"
    MOMENTUM = "MOMENTUM"
    VOLATILITY = "VOLATILITY"
    TREND = "TREND"
    VOLUME = "VOLUME"
    DRAWDOWN = "DRAWDOWN"
    REGIME = "REGIME"


class WindowSemantics(StrEnum):
    NONE = "NONE"
    CONSECUTIVE_DAILY_OBSERVATIONS = "CONSECUTIVE_DAILY_OBSERVATIONS"


class MissingDataPolicy(StrEnum):
    REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS = "REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS"


class AvailabilityPolicy(StrEnum):
    MAXIMUM_INPUT_AVAILABILITY = "MAXIMUM_INPUT_AVAILABILITY"


@dataclass(frozen=True, slots=True)
class FeatureDependency:
    feature_id: FeatureId
    feature_version: str

    def __post_init__(self) -> None:
        if not self.feature_version.strip():
            raise ValueError("dependency feature_version must be nonempty")


@dataclass(frozen=True, slots=True)
class FeatureMetadata:
    feature_id: FeatureId
    feature_version: str
    feature_name: str
    description: str
    category: FeatureCategory
    output_type: FeatureValueType
    output_unit: str
    dependencies: tuple[FeatureDependency, ...]
    required_market_fields: tuple[str, ...]
    lookback_count: int
    warmup_count: int
    window_semantics: WindowSemantics
    stateful: bool
    frequency: str
    missing_data_policy: MissingDataPolicy
    availability_policy: AvailabilityPolicy
    numerical_dtype: str
    numerical_tolerance_profile: str
    implementation_reference: str
    formula_reference: str

    def __post_init__(self) -> None:
        for name in (
            "feature_version",
            "feature_name",
            "description",
            "output_unit",
            "frequency",
            "numerical_dtype",
            "numerical_tolerance_profile",
            "implementation_reference",
            "formula_reference",
        ):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must be nonempty")
        if self.lookback_count < 0 or self.warmup_count < 0:
            raise ValueError("lookback_count and warmup_count must be nonnegative")
        if self.warmup_count < self.lookback_count:
            raise ValueError("warmup_count cannot be smaller than lookback_count")
        if self.numerical_dtype != "float64":
            raise ValueError("initial feature numerical dtype must be float64")
        if len(set(self.required_market_fields)) != len(self.required_market_fields):
            raise ValueError("required market fields must be unique")
        supported_fields = {
            "open",
            "high",
            "low",
            "close",
            "base_volume",
            "quote_volume",
            "bar_start_ns",
            "bar_end_ns",
            "available_at_ns",
        }
        unsupported = set(self.required_market_fields) - supported_fields
        if unsupported:
            raise ValueError(f"unsupported canonical market fields: {sorted(unsupported)}")
        dependency_ids = [item.feature_id for item in self.dependencies]
        if len(set(dependency_ids)) != len(dependency_ids):
            raise ValueError("feature dependencies must be unique")
