"""Moving-average features and descriptive trend classification."""

from __future__ import annotations

from momentum_research_lab.features.base import (
    FeatureComputation,
    FeatureState,
    FeatureStateSnapshot,
)
from momentum_research_lab.features.execution_context import FeatureObservation
from momentum_research_lab.features.identifiers import FeatureId
from momentum_research_lab.features.metadata import (
    AvailabilityPolicy,
    FeatureCategory,
    FeatureDependency,
    FeatureMetadata,
    FeatureValueType,
    MissingDataPolicy,
    WindowSemantics,
)
from momentum_research_lab.features.operator_features import RollingMarketFieldFeature
from momentum_research_lab.features.results import FeatureResult
from momentum_research_lab.features.validity import FeatureValidity, FeatureValidityStatus


def create_sma_feature(window: int) -> RollingMarketFieldFeature:
    return RollingMarketFieldFeature(
        feature_id=f"trend.sma.close.{window}d",
        name=f"{window}-day simple moving average",
        description=f"Arithmetic mean of the latest {window} consecutive completed daily closes.",
        category=FeatureCategory.TREND,
        field="close",
        window=window,
        unit="quote_currency_per_base_asset",
        operator_kind="mean",
        formula_reference=f"stage-5:F07:{window}d",
        nonnegative=False,
    )


class TrendSpreadFeature:
    """20/50 SMA spread with same-boundary dependency validation."""

    feature_id = FeatureId("trend.sma_spread.20_50")
    implementation_version = "1.0.0"
    reference_id = "stage-5-reference:trend-spread-v1"
    metadata = FeatureMetadata(
        feature_id=feature_id,
        feature_version="1.0.0",
        feature_name="20/50 SMA spread",
        description="Relative spread between the 20-day and 50-day simple moving averages.",
        category=FeatureCategory.TREND,
        output_type=FeatureValueType.NUMERIC,
        output_unit="decimal_spread",
        dependencies=(
            FeatureDependency(FeatureId("trend.sma.close.20d"), "1.0.0"),
            FeatureDependency(FeatureId("trend.sma.close.50d"), "1.0.0"),
        ),
        required_market_fields=(),
        lookback_count=50,
        warmup_count=50,
        window_semantics=WindowSemantics.CONSECUTIVE_DAILY_OBSERVATIONS,
        stateful=False,
        frequency="1d",
        missing_data_policy=MissingDataPolicy.REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS,
        availability_policy=AvailabilityPolicy.MAXIMUM_INPUT_AVAILABILITY,
        numerical_dtype="float64",
        numerical_tolerance_profile="float64_relative_1e-12_absolute_1e-14",
        implementation_reference="features.trend.moving_averages.TrendSpreadFeature",
        formula_reference="stage-5:F08",
    )

    def initialize(self, observation: FeatureObservation) -> None:
        return None

    def update(
        self,
        observation: FeatureObservation,
        dependencies: tuple[FeatureResult, ...],
        state: FeatureState | None,
    ) -> FeatureComputation:
        if state is not None or len(dependencies) != 2:
            raise ValueError("trend spread requires exactly two stateless dependencies")
        fast, slow = dependencies
        if fast.feature_id != FeatureId("trend.sma.close.20d") or slow.feature_id != FeatureId(
            "trend.sma.close.50d"
        ):
            raise ValueError("trend spread dependency identifiers do not match SMA20/SMA50")
        if fast.value is None or slow.value is None:
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.DEPENDENCY_INVALID,
                    "SMA_DEPENDENCY_UNAVAILABLE",
                    "both 20-day and 50-day SMA values must be valid",
                ),
                0,
                50,
                0,
                None,
            )
        if float(slow.value) <= 0:
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.NUMERICALLY_UNSTABLE,
                    "SMA50_NONPOSITIVE",
                    "50-day SMA must be positive for a relative spread",
                ),
                0,
                50,
                0,
                None,
            )
        value = float(fast.value) / float(slow.value) - 1.0
        return FeatureComputation(
            value,
            FeatureValidity(FeatureValidityStatus.VALID),
            2,
            50,
            50,
            None,
        )

    def restore_state(self, snapshot: FeatureStateSnapshot) -> FeatureState:
        raise ValueError("stateless trend spread has no restorable state")


class TrendRegimeFeature:
    """Descriptive UP/DOWN/FLAT classification from the 20/50 SMA spread."""

    feature_id = FeatureId("regime.trend.20_50")
    implementation_version = "1.0.0"
    reference_id = "stage-5-reference:trend-regime-v1"
    metadata = FeatureMetadata(
        feature_id=feature_id,
        feature_version="1.0.0",
        feature_name="20/50 SMA trend regime",
        description="UP when the 20/50 SMA spread is positive, DOWN when negative, else FLAT.",
        category=FeatureCategory.REGIME,
        output_type=FeatureValueType.CATEGORICAL,
        output_unit="category",
        dependencies=(FeatureDependency(FeatureId("trend.sma_spread.20_50"), "1.0.0"),),
        required_market_fields=(),
        lookback_count=50,
        warmup_count=50,
        window_semantics=WindowSemantics.CONSECUTIVE_DAILY_OBSERVATIONS,
        stateful=False,
        frequency="1d",
        missing_data_policy=MissingDataPolicy.REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS,
        availability_policy=AvailabilityPolicy.MAXIMUM_INPUT_AVAILABILITY,
        numerical_dtype="float64",
        numerical_tolerance_profile="exact_sign",
        implementation_reference="features.trend.moving_averages.TrendRegimeFeature",
        formula_reference="stage-5:F09",
    )

    def initialize(self, observation: FeatureObservation) -> None:
        return None

    def update(
        self,
        observation: FeatureObservation,
        dependencies: tuple[FeatureResult, ...],
        state: FeatureState | None,
    ) -> FeatureComputation:
        if state is not None or len(dependencies) != 1:
            raise ValueError("trend regime requires exactly one stateless dependency")
        spread = dependencies[0]
        if spread.feature_id != FeatureId("trend.sma_spread.20_50"):
            raise ValueError("trend regime requires the registered 20/50 SMA spread")
        if not spread.validity.is_valid or spread.value is None:
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.DEPENDENCY_INVALID,
                    "TREND_SPREAD_UNAVAILABLE",
                    "20/50 SMA spread is not valid",
                ),
                0,
                50,
                0,
                None,
            )
        value = float(spread.value)
        regime = "UP" if value > 0 else "DOWN" if value < 0 else "FLAT"
        return FeatureComputation(
            regime,
            FeatureValidity(FeatureValidityStatus.VALID),
            1,
            50,
            50,
            None,
        )

    def restore_state(self, snapshot: FeatureStateSnapshot) -> FeatureState:
        raise ValueError("stateless trend regime has no restorable state")
