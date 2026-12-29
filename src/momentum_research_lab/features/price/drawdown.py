"""Rolling 90-day price high and instrument-level drawdown."""

from __future__ import annotations

import math
from decimal import Decimal

from momentum_research_lab.features.base import FeatureComputation, FeatureState, FeatureStateSnapshot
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


def create_rolling_high_feature() -> RollingMarketFieldFeature:
    return RollingMarketFieldFeature(
        feature_id="price.high.rolling_max.90d",
        name="90-day rolling high",
        description="Maximum high price over the latest 90 consecutive completed daily bars.",
        category=FeatureCategory.PRICE,
        field="high",
        window=90,
        unit="quote_currency_per_base_asset",
        operator_kind="maximum",
        formula_reference="stage-5:F14",
        nonnegative=False,
    )


class RollingDrawdownFeature:
    """Current close drawdown from the current-inclusive 90-day rolling high."""

    feature_id = FeatureId("drawdown.close_from_rolling_high.90d")
    implementation_version = "1.0.0"
    reference_id = "stage-5-reference:rolling-drawdown-v1"
    metadata = FeatureMetadata(
        feature_id=feature_id,
        feature_version="1.0.0",
        feature_name="Close drawdown from 90-day high",
        description="Current close divided by current-inclusive rolling 90-day high minus one.",
        category=FeatureCategory.DRAWDOWN,
        output_type=FeatureValueType.NUMERIC,
        output_unit="decimal_drawdown",
        dependencies=(
            FeatureDependency(FeatureId("price.high.rolling_max.90d"), "1.0.0"),
        ),
        required_market_fields=("close",),
        lookback_count=90,
        warmup_count=90,
        window_semantics=WindowSemantics.CONSECUTIVE_DAILY_OBSERVATIONS,
        stateful=False,
        frequency="1d",
        missing_data_policy=MissingDataPolicy.REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS,
        availability_policy=AvailabilityPolicy.MAXIMUM_INPUT_AVAILABILITY,
        numerical_dtype="float64",
        numerical_tolerance_profile="float64_relative_1e-12_absolute_1e-14",
        implementation_reference="features.price.drawdown.RollingDrawdownFeature",
        formula_reference="stage-5:F15",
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
            raise ValueError("drawdown requires one rolling-high dependency")
        rolling_high = dependencies[0]
        if rolling_high.feature_id != FeatureId("price.high.rolling_max.90d"):
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.DEPENDENCY_INVALID,
                    "ROLLING_HIGH_ID_MISMATCH",
                    "dependency is not the registered 90-day rolling high",
                ),
                0,
                90,
                0,
                None,
            )
        if not rolling_high.validity.is_valid or rolling_high.value is None:
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.DEPENDENCY_INVALID,
                    "ROLLING_HIGH_UNAVAILABLE",
                    "90-day rolling high is not valid",
                ),
                0,
                90,
                0,
                None,
            )
        close = observation.bar.close.amount
        if not isinstance(close, Decimal) or not close.is_finite() or close <= 0:
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.INVALID_INPUT,
                    "CLOSE_INVALID",
                    "current close must be positive and finite",
                ),
                0,
                90,
                0,
                None,
            )
        high = float(rolling_high.value)
        numeric_close = float(close)
        if not math.isfinite(high) or high <= 0 or not math.isfinite(numeric_close):
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.NUMERICALLY_UNSTABLE,
                    "DRAWNDOWN_INPUT_UNSTABLE",
                    "rolling high or close is not positive finite float64",
                ),
                0,
                90,
                0,
                None,
            )
        value = numeric_close / high - 1.0
        if not math.isfinite(value) or value > 0:
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.INVALID_INPUT,
                    "CLOSE_ABOVE_ROLLING_HIGH",
                    "current close cannot exceed a current-inclusive rolling high",
                ),
                0,
                90,
                0,
                None,
            )
        return FeatureComputation(
            value,
            FeatureValidity(FeatureValidityStatus.VALID),
            90,
            90,
            90,
            None,
        )

    def restore_state(self, snapshot: FeatureStateSnapshot) -> FeatureState:
        raise ValueError("stateless drawdown feature has no restorable state")
