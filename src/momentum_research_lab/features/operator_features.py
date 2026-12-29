"""Reusable rolling market-field features backed by Stage 4 numerical operators."""

from __future__ import annotations

import math
from collections import deque
from decimal import Decimal
from typing import cast
from typing import cast

from momentum_research_lab.computation.operators.rolling_mean import RollingMean
from momentum_research_lab.computation.operators.rolling_minmax import RollingMinMax
from momentum_research_lab.computation.operators.rolling_quantile import RollingQuantile
from momentum_research_lab.computation.states import OperatorStatus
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
    FeatureMetadata,
    FeatureValueType,
    MissingDataPolicy,
    WindowSemantics,
)
from momentum_research_lab.features.results import FeatureResult
from momentum_research_lab.features.validity import FeatureValidity, FeatureValidityStatus
from momentum_research_lab.features.window_state import OperatorWindowState


class RollingMarketFieldFeature:
    """Rolling mean, median or maximum over one canonical market field."""

    implementation_version = "1.0.0"
    reference_id = "stage-5-reference:rolling-market-field-v1"

    def __init__(
        self,
        *,
        feature_id: str,
        name: str,
        description: str,
        category: FeatureCategory,
        field: str,
        window: int,
        unit: str,
        operator_kind: str,
        formula_reference: str,
        nonnegative: bool = True,
    ) -> None:
        if isinstance(window, bool) or not isinstance(window, int) or window <= 0:
            raise ValueError("rolling feature window must be a positive integer")
        if operator_kind not in {"mean", "median", "maximum"}:
            raise ValueError("unsupported rolling operator kind")
        self.window = window
        self.field = field
        self.operator_kind = operator_kind
        self.nonnegative = nonnegative
        self.feature_id = FeatureId(feature_id)
        self.metadata = FeatureMetadata(
            feature_id=self.feature_id,
            feature_version="1.0.0",
            feature_name=name,
            description=description,
            category=category,
            output_type=FeatureValueType.NUMERIC,
            output_unit=unit,
            dependencies=(),
            required_market_fields=(field,),
            lookback_count=window,
            warmup_count=window,
            window_semantics=WindowSemantics.CONSECUTIVE_DAILY_OBSERVATIONS,
            stateful=True,
            frequency="1d",
            missing_data_policy=MissingDataPolicy.REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS,
            availability_policy=AvailabilityPolicy.MAXIMUM_INPUT_AVAILABILITY,
            numerical_dtype="float64",
            numerical_tolerance_profile="float64_relative_1e-12_absolute_1e-14",
            implementation_reference="features.operator_features.RollingMarketFieldFeature",
            formula_reference=formula_reference,
        )

    def _new_operator(self) -> RollingMean | RollingQuantile | RollingMinMax:
        if self.operator_kind == "mean":
            return RollingMean(self.window)
        if self.operator_kind == "median":
            return RollingQuantile(self.window, 0.5)
        return RollingMinMax(self.window)

    def initialize(self, observation: FeatureObservation) -> OperatorWindowState:
        return OperatorWindowState(
            self._new_operator(),
            self.window,
            deque(maxlen=self.window),
            deque(maxlen=self.window),
        )

    def update(
        self,
        observation: FeatureObservation,
        dependencies: tuple[FeatureResult, ...],
        state: FeatureState | None,
    ) -> FeatureComputation:
        if dependencies:
            raise ValueError("rolling market field feature has no feature dependencies")
        if not isinstance(state, OperatorWindowState) or state.window_size != self.window:
            raise ValueError("rolling market field state is incompatible")
        raw = getattr(observation.bar, self.field)
        if raw is None:
            return self._invalid(state, "MARKET_FIELD_MISSING", f"{self.field} is required")
        decimal_value = raw if isinstance(raw, Decimal) else raw.amount
        if (
            not isinstance(decimal_value, Decimal)
            or not decimal_value.is_finite()
            or (decimal_value < 0 if self.nonnegative else decimal_value <= 0)
        ):
            return self._invalid(
                state,
                "MARKET_FIELD_INVALID",
                f"{self.field} is outside its valid domain",
            )
        numeric = float(decimal_value)
        if not math.isfinite(numeric) or (numeric < 0 if self.nonnegative else numeric <= 0):
            return self._invalid(
                state,
                "MARKET_FIELD_NOT_REPRESENTABLE",
                f"{self.field} cannot be represented as float64",
                FeatureValidityStatus.NUMERICALLY_UNSTABLE,
            )
        operator = cast(RollingMean | RollingQuantile | RollingMinMax, state.operator)
        operator_result = operator.update(
            numeric, observation.context.observation_ts_ns.value
        )
        state.append_lineage(observation.context.available_at_ns, observation.source_record_id)
        status = operator_result.status
        if status is OperatorStatus.WARMING_UP:
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.WARMING_UP,
                    "ROLLING_WINDOW_INCOMPLETE",
                    f"{self.window} consecutive valid daily observations are required",
                ),
                len(state.available_at_ns),
                self.window,
                len(state.available_at_ns),
                state,
                available_at_ns=state.latest_availability,
                input_record_ids=tuple(state.source_record_ids),
            )
        if status is not OperatorStatus.VALID or operator_result.value is None:
            return self._invalid(
                state,
                "ROLLING_OPERATOR_INVALID",
                f"Stage 4 operator returned {status.value}",
                FeatureValidityStatus.NUMERICALLY_UNSTABLE,
            )
        value = operator_result.value
        if isinstance(value, tuple):
            value = value[1]
        if not math.isfinite(float(value)):
            return self._invalid(
                state,
                "ROLLING_RESULT_NOT_FINITE",
                "rolling operator returned a non-finite result",
                FeatureValidityStatus.NUMERICALLY_UNSTABLE,
            )
        return FeatureComputation(
            float(value),
            FeatureValidity(FeatureValidityStatus.VALID),
            self.window,
            self.window,
            self.window,
            state,
            available_at_ns=state.latest_availability,
            input_record_ids=tuple(state.source_record_ids),
        )

    def _invalid(
        self,
        state: OperatorWindowState,
        reason_code: str,
        reason: str,
        status: FeatureValidityStatus = FeatureValidityStatus.INVALID_INPUT,
    ) -> FeatureComputation:
        state.operator.reset()
        state.available_at_ns.clear()
        state.source_record_ids.clear()
        return FeatureComputation(
            None,
            FeatureValidity(status, reason_code, reason),
            0,
            self.window,
            0,
            state,
        )

    def restore_state(self, snapshot: FeatureStateSnapshot) -> OperatorWindowState:
        state = OperatorWindowState.restore(snapshot, type(self._new_operator()))
        if state.window_size != self.window:
            raise ValueError("rolling market field snapshot window mismatch")
        return state
