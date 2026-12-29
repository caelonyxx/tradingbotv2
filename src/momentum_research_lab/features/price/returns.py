"""Simple and logarithmic daily close returns."""

from __future__ import annotations

import math
from collections import deque
from decimal import Decimal

from momentum_research_lab.computation.buffers.ring_buffer import RingBuffer
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.features.base import (
    FeatureComputation,
    FeatureState,
    FeatureStateSnapshot,
)
from momentum_research_lab.features.execution_context import FeatureObservation
from momentum_research_lab.features.results import FeatureResult
from momentum_research_lab.features.identifiers import FeatureId
from momentum_research_lab.features.metadata import (
    AvailabilityPolicy,
    FeatureCategory,
    FeatureMetadata,
    FeatureValueType,
    MissingDataPolicy,
    WindowSemantics,
)
from momentum_research_lab.features.validity import FeatureValidity, FeatureValidityStatus
from momentum_research_lab.features.window_state import PriceWindowState


class DailyCloseReturnFeature:
    """Two-close simple or log return with source availability lineage."""

    implementation_version = "1.0.0"
    reference_id = "stage-5-reference:price-daily-returns-v1"

    def __init__(self, *, logarithmic: bool = False) -> None:
        self.logarithmic = logarithmic
        self.feature_id = FeatureId(
            "price.log_return.1d" if logarithmic else "price.simple_return.1d"
        )
        self.metadata = FeatureMetadata(
            feature_id=self.feature_id,
            feature_version="1.0.0",
            feature_name="Daily log return" if logarithmic else "Daily simple return",
            description=(
                "Natural logarithm of consecutive completed daily close ratio."
                if logarithmic
                else "Simple return between consecutive completed daily closes."
            ),
            category=FeatureCategory.PRICE,
            output_type=FeatureValueType.NUMERIC,
            output_unit="log_return" if logarithmic else "decimal_return",
            dependencies=(),
            required_market_fields=("close",),
            lookback_count=2,
            warmup_count=2,
            window_semantics=WindowSemantics.CONSECUTIVE_DAILY_OBSERVATIONS,
            stateful=True,
            frequency="1d",
            missing_data_policy=MissingDataPolicy.REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS,
            availability_policy=AvailabilityPolicy.MAXIMUM_INPUT_AVAILABILITY,
            numerical_dtype="float64",
            numerical_tolerance_profile="float64_relative_1e-12_absolute_1e-14",
            implementation_reference="features.price.returns.DailyCloseReturnFeature",
            formula_reference="stage-5:F01-F02",
        )

    def initialize(self, observation: FeatureObservation) -> PriceWindowState:
        return PriceWindowState(
            RingBuffer(2),
            deque(maxlen=2),
            deque(maxlen=2),
            deque(maxlen=2),
        )

    def update(
        self,
        observation: FeatureObservation,
        dependencies: tuple[FeatureResult, ...],
        state: FeatureState | None,
    ) -> FeatureComputation:
        if dependencies:
            raise ValueError("daily close return feature has no feature dependencies")
        if not isinstance(state, PriceWindowState):
            raise ValueError("daily close return state must be initialized")
        close = observation.bar.close.amount
        if not isinstance(close, Decimal) or not close.is_finite() or close <= 0:
            return self._invalid(
                state,
                "CLOSE_NOT_POSITIVE_FINITE",
                "close must be positive and finite",
            )
        close_float = float(close)
        if not math.isfinite(close_float) or close_float <= 0:
            return self._invalid(
                state,
                "CLOSE_NOT_REPRESENTABLE",
                "close cannot be represented as a positive finite float64",
                FeatureValidityStatus.NUMERICALLY_UNSTABLE,
            )
        state.append(
            close_float,
            str(close),
            observation.context.available_at_ns,
            observation.context.observation_ts_ns,
            observation.source_record_id,
        )
        count = len(state.buffer)
        if count < 2:
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.WARMING_UP,
                    "INSUFFICIENT_CLOSE_HISTORY",
                    "two consecutive valid daily closes are required",
                ),
                count,
                2,
                count,
                state,
                available_at_ns=state.latest_availability,
                input_record_ids=tuple(state.source_record_ids),
            )
        previous = state.buffer.to_tuple()[-2]
        current = state.buffer.to_tuple()[-1]
        if self.logarithmic:
            value = math.log(current) - math.log(previous)
        else:
            value = current / previous - 1.0
        if not math.isfinite(value):
            return self._invalid(
                state,
                "RETURN_NOT_FINITE",
                "daily return calculation produced a non-finite float64",
                FeatureValidityStatus.NUMERICALLY_UNSTABLE,
            )
        return FeatureComputation(
            value,
            FeatureValidity(FeatureValidityStatus.VALID),
            2,
            2,
            2,
            state,
            available_at_ns=state.latest_availability,
            input_record_ids=tuple(state.source_record_ids),
        )

    @staticmethod
    def _invalid(
        state: PriceWindowState,
        reason_code: str,
        reason: str,
        status: FeatureValidityStatus = FeatureValidityStatus.INVALID_INPUT,
    ) -> FeatureComputation:
        state.buffer.clear()
        state.available_at_ns.clear()
        state.source_record_ids.clear()
        state.decimal_values.clear()
        return FeatureComputation(
            None,
            FeatureValidity(status, reason_code, reason),
            0,
            2,
            0,
            state,
        )

    def restore_state(self, snapshot: FeatureStateSnapshot) -> PriceWindowState:
        return PriceWindowState.restore(snapshot)
