"""Causal descriptive momentum, volatility and combined market regimes."""

from __future__ import annotations

import json
from collections import deque
from dataclasses import dataclass

from momentum_research_lab.computation.operators.rolling_quantile import RollingQuantile
from momentum_research_lab.domain.primitives import TimestampNs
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
from momentum_research_lab.features.results import FeatureResult
from momentum_research_lab.features.validity import FeatureValidity, FeatureValidityStatus


class MomentumRegimeFeature:
    """Positive/non-positive descriptive state from the canonical 28D momentum."""

    feature_id = FeatureId("regime.momentum.28")
    implementation_version = "1.0.0"
    reference_id = "stage-5-reference:momentum-regime-v1"
    metadata = FeatureMetadata(
        feature_id=feature_id,
        feature_version="1.0.0",
        feature_name="28-day momentum regime",
        description=(
            "POSITIVE for strictly positive exact Decimal momentum; otherwise NON_POSITIVE."
        ),
        category=FeatureCategory.REGIME,
        output_type=FeatureValueType.CATEGORICAL,
        output_unit="category",
        dependencies=(FeatureDependency(FeatureId("momentum.close_return.28d"), "1.0.0"),),
        required_market_fields=(),
        lookback_count=29,
        warmup_count=29,
        window_semantics=WindowSemantics.CONSECUTIVE_DAILY_OBSERVATIONS,
        stateful=False,
        frequency="1d",
        missing_data_policy=MissingDataPolicy.REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS,
        availability_policy=AvailabilityPolicy.MAXIMUM_INPUT_AVAILABILITY,
        numerical_dtype="float64",
        numerical_tolerance_profile="exact_decimal_sign",
        implementation_reference="features.regime.combined.MomentumRegimeFeature",
        formula_reference="stage-5:F17",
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
            raise ValueError("momentum regime requires one stateless dependency")
        momentum = dependencies[0]
        if momentum.feature_id != FeatureId("momentum.close_return.28d"):
            raise ValueError("momentum regime requires the canonical 28-day momentum feature")
        if momentum.exact_sign is None:
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.DEPENDENCY_INVALID,
                    "MOMENTUM_EXACT_SIGN_MISSING",
                    "canonical 28-day momentum exact sign is unavailable",
                ),
                0,
                29,
                0,
                None,
            )
        regime = "POSITIVE" if momentum.exact_sign > 0 else "NON_POSITIVE"
        return FeatureComputation(
            regime,
            FeatureValidity(FeatureValidityStatus.VALID),
            1,
            29,
            29,
            None,
        )

    def restore_state(self, snapshot: FeatureStateSnapshot) -> FeatureState:
        raise ValueError("stateless momentum regime has no restorable state")


@dataclass(slots=True)
class VolatilityRegimeState:
    quantile: RollingQuantile
    available_at_ns: deque[int]
    prior_result_ids: deque[str]

    def __post_init__(self) -> None:
        if self.quantile.window_size != 252 or self.quantile.quantile != 0.5:
            raise ValueError("volatility regime requires an exact 252-observation median")
        if self.available_at_ns.maxlen != 252 or self.prior_result_ids.maxlen != 252:
            raise ValueError("volatility regime state must retain 252 prior observations")
        if len(self.available_at_ns) != len(self.prior_result_ids):
            raise ValueError("volatility regime lineage histories must align")

    def snapshot(self) -> FeatureStateSnapshot:
        return FeatureStateSnapshot(
            1,
            (self.quantile.snapshot(),),
            (
                (
                    "available_at_ns_json",
                    json.dumps(list(self.available_at_ns), separators=(",", ":")),
                ),
                (
                    "prior_result_ids_json",
                    json.dumps(list(self.prior_result_ids), separators=(",", ":")),
                ),
            ),
        )


class VolatilityRegimeFeature:
    """Compare current RV20 with the median of the previous 252 RV20 results."""

    feature_id = FeatureId("regime.volatility.rv20_vs_prior252_median")
    implementation_version = "1.0.0"
    reference_id = "stage-5-reference:volatility-regime-v1"
    metadata = FeatureMetadata(
        feature_id=feature_id,
        feature_version="1.0.0",
        feature_name="RV20 historical volatility regime",
        description="HIGH when current RV20 exceeds the median of the prior 252 RV20 observations.",
        category=FeatureCategory.REGIME,
        output_type=FeatureValueType.CATEGORICAL,
        output_unit="category",
        dependencies=(FeatureDependency(FeatureId("volatility.realized_log_return.20d"), "1.0.0"),),
        required_market_fields=(),
        lookback_count=273,
        warmup_count=273,
        window_semantics=WindowSemantics.CONSECUTIVE_DAILY_OBSERVATIONS,
        stateful=True,
        frequency="1d",
        missing_data_policy=MissingDataPolicy.REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS,
        availability_policy=AvailabilityPolicy.MAXIMUM_INPUT_AVAILABILITY,
        numerical_dtype="float64",
        numerical_tolerance_profile="float64_relative_1e-12_absolute_1e-14",
        implementation_reference="features.regime.combined.VolatilityRegimeFeature",
        formula_reference="stage-5:F16",
    )

    def initialize(self, observation: FeatureObservation) -> VolatilityRegimeState:
        return VolatilityRegimeState(
            RollingQuantile(252, 0.5),
            deque(maxlen=252),
            deque(maxlen=252),
        )

    def update(
        self,
        observation: FeatureObservation,
        dependencies: tuple[FeatureResult, ...],
        state: FeatureState | None,
    ) -> FeatureComputation:
        if not isinstance(state, VolatilityRegimeState) or len(dependencies) != 1:
            raise ValueError("volatility regime requires its initialized state and RV20 dependency")
        current = dependencies[0]
        if current.feature_id != FeatureId("volatility.realized_log_return.20d"):
            raise ValueError("volatility regime requires the registered RV20 feature")
        if not current.validity.is_valid or current.value is None:
            state.quantile.reset()
            state.available_at_ns.clear()
            state.prior_result_ids.clear()
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.DEPENDENCY_INVALID,
                    "RV20_DEPENDENCY_INVALID",
                    "current RV20 feature is invalid",
                ),
                0,
                273,
                0,
                state,
            )
        if isinstance(current.value, bool) or not isinstance(current.value, (int, float)):
            state.quantile.reset()
            state.available_at_ns.clear()
            state.prior_result_ids.clear()
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.INVALID_INPUT,
                    "RV20_NOT_NUMERIC",
                    "RV20 dependency must contain a numeric value",
                ),
                0,
                273,
                0,
                state,
            )
        current_value = float(current.value)
        if current_value < 0:
            state.quantile.reset()
            state.available_at_ns.clear()
            state.prior_result_ids.clear()
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.INVALID_INPUT,
                    "RV20_NEGATIVE",
                    "realized volatility cannot be negative",
                ),
                0,
                273,
                0,
                state,
            )
        prior_count = len(state.available_at_ns)
        current_availability = current.available_at_ns.value
        if prior_count < 252:
            prior_ids = tuple(state.prior_result_ids)
            state.quantile.update(current_value, observation.context.observation_ts_ns.value)
            state.available_at_ns.append(current_availability)
            state.prior_result_ids.append(current.feature_result_id)
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.WARMING_UP,
                    "PRIOR_RV20_HISTORY_INCOMPLETE",
                    "252 prior valid contiguous RV20 observations are required",
                ),
                prior_count + 1,
                273,
                21 + prior_count,
                state,
                available_at_ns=TimestampNs(max((*state.available_at_ns, current_availability))),
                dependency_result_ids=prior_ids,
            )
        median = state.quantile.current()
        if median.value is None or isinstance(median.value, tuple):
            raise ValueError("full 252-observation volatility median unexpectedly unavailable")
        regime = "HIGH" if current_value > median.value else "NORMAL"
        prior_availability = tuple(state.available_at_ns)
        prior_ids = tuple(state.prior_result_ids)
        state.quantile.update(current_value, observation.context.observation_ts_ns.value)
        state.available_at_ns.append(current_availability)
        state.prior_result_ids.append(current.feature_result_id)
        return FeatureComputation(
            regime,
            FeatureValidity(FeatureValidityStatus.VALID),
            253,
            273,
            273,
            state,
            available_at_ns=TimestampNs(max((*prior_availability, current_availability))),
            dependency_result_ids=prior_ids,
        )

    def restore_state(self, snapshot: FeatureStateSnapshot) -> VolatilityRegimeState:
        if len(snapshot.operator_snapshots) != 1:
            raise ValueError("volatility regime snapshot requires one quantile operator")
        values = dict(snapshot.scalar_state)
        if "available_at_ns_json" not in values:
            raise KeyError("available_at_ns_json")
        if "prior_result_ids_json" not in values:
            raise KeyError("prior_result_ids_json")
        availability_json = values["available_at_ns_json"]
        result_ids_json = values["prior_result_ids_json"]
        if not isinstance(availability_json, str) or not isinstance(result_ids_json, str):
            raise ValueError("volatility regime snapshot lineage must be JSON text")
        availability = json.loads(availability_json)
        result_ids = json.loads(result_ids_json)
        return VolatilityRegimeState(
            RollingQuantile.from_snapshot(snapshot.operator_snapshots[0]),
            deque((int(value) for value in availability), maxlen=252),
            deque((str(value) for value in result_ids), maxlen=252),
        )


class CombinedMarketStateFeature:
    """Combine the three descriptive regime dimensions without trading logic."""

    feature_id = FeatureId("regime.market_state.daily")
    implementation_version = "1.0.0"
    reference_id = "stage-5-reference:combined-market-state-v1"
    metadata = FeatureMetadata(
        feature_id=feature_id,
        feature_version="1.0.0",
        feature_name="Combined daily descriptive market state",
        description="Categorical combination of trend, volatility and 28-day momentum regimes.",
        category=FeatureCategory.REGIME,
        output_type=FeatureValueType.CATEGORICAL,
        output_unit="category",
        dependencies=(
            FeatureDependency(FeatureId("regime.trend.20_50"), "1.0.0"),
            FeatureDependency(FeatureId("regime.volatility.rv20_vs_prior252_median"), "1.0.0"),
            FeatureDependency(FeatureId("regime.momentum.28"), "1.0.0"),
        ),
        required_market_fields=(),
        lookback_count=273,
        warmup_count=273,
        window_semantics=WindowSemantics.CONSECUTIVE_DAILY_OBSERVATIONS,
        stateful=False,
        frequency="1d",
        missing_data_policy=MissingDataPolicy.REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS,
        availability_policy=AvailabilityPolicy.MAXIMUM_INPUT_AVAILABILITY,
        numerical_dtype="float64",
        numerical_tolerance_profile="exact_categorical",
        implementation_reference="features.regime.combined.CombinedMarketStateFeature",
        formula_reference="stage-5:F18",
    )

    def initialize(self, observation: FeatureObservation) -> None:
        return None

    def update(
        self,
        observation: FeatureObservation,
        dependencies: tuple[FeatureResult, ...],
        state: FeatureState | None,
    ) -> FeatureComputation:
        if state is not None or len(dependencies) != 3:
            raise ValueError("combined market state requires three stateless dependencies")
        trend, volatility, momentum = dependencies
        expected_ids = (
            FeatureId("regime.trend.20_50"),
            FeatureId("regime.volatility.rv20_vs_prior252_median"),
            FeatureId("regime.momentum.28"),
        )
        if tuple(item.feature_id for item in dependencies) != expected_ids:
            raise ValueError("combined market state dependency identifiers do not match")
        values = (trend.value, volatility.value, momentum.value)
        if any(not item.validity.is_valid or item.value is None for item in dependencies):
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.DEPENDENCY_INVALID,
                    "COMBINED_REGIME_DEPENDENCY_INVALID",
                    "trend, volatility and momentum regimes must all be valid",
                ),
                0,
                273,
                0,
                None,
            )
        if values[0] not in {"UP", "DOWN", "FLAT"}:
            raise ValueError("unsupported trend regime value")
        if values[1] not in {"HIGH", "NORMAL"}:
            raise ValueError("unsupported volatility regime value")
        if values[2] not in {"POSITIVE", "NON_POSITIVE"}:
            raise ValueError("unsupported momentum regime value")
        value = f"{values[0]}_{values[1]}_{values[2]}"
        return FeatureComputation(
            value,
            FeatureValidity(FeatureValidityStatus.VALID),
            3,
            273,
            273,
            None,
        )

    def restore_state(self, snapshot: FeatureStateSnapshot) -> None:
        raise ValueError("stateless combined market state has no restorable state")
