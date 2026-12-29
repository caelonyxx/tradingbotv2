"""Rolling sample realized volatility and annualized derivatives."""

from __future__ import annotations

import json
import math
from collections import deque
from dataclasses import dataclass
from decimal import Decimal

from momentum_research_lab.computation.buffers.ring_buffer import RingBuffer, RingBufferSnapshot
from momentum_research_lab.computation.operators.rolling_variance import RollingVariance
from momentum_research_lab.computation.snapshots.operator_snapshot import OperatorSnapshot
from momentum_research_lab.computation.states import OperatorStatus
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


@dataclass(slots=True)
class RealizedVolatilityState:
    window: int
    variance: RollingVariance
    last_close: RingBuffer
    available_at_ns: deque[int]
    source_record_ids: deque[str]

    def __post_init__(self) -> None:
        if self.variance.window_size != self.window or self.variance.ddof != 1:
            raise ValueError("realized volatility operator must use sample variance")
        if self.last_close.capacity != 2:
            raise ValueError("realized volatility requires a two-close bridge")
        if self.available_at_ns.maxlen != self.window + 1:
            raise ValueError("realized volatility availability capacity mismatch")
        if self.source_record_ids.maxlen != self.window + 1:
            raise ValueError("realized volatility lineage capacity mismatch")
        if len(self.available_at_ns) != len(self.source_record_ids):
            raise ValueError("realized volatility lineage histories must align")

    def snapshot(self) -> FeatureStateSnapshot:
        ring = self.last_close.snapshot()
        ring_snapshot = OperatorSnapshot.create(
            "ring_buffer",
            "1.0.0",
            {"capacity": ring.capacity},
            {
                "schema_version": ring.schema_version,
                "values": list(ring.values),
                "timestamps_ns": list(ring.timestamps_ns),
            },
        )
        return FeatureStateSnapshot(
            1,
            (self.variance.snapshot(), ring_snapshot),
            (
                ("window", self.window),
                (
                    "available_at_ns_json",
                    json.dumps(list(self.available_at_ns), separators=(",", ":")),
                ),
                (
                    "source_record_ids_json",
                    json.dumps(list(self.source_record_ids), separators=(",", ":")),
                ),
            ),
        )


class RealizedVolatilityFeature:
    """Sample standard deviation of N consecutive daily log returns."""

    implementation_version = "1.0.0"
    reference_id = "stage-5-reference:realized-volatility-v1"

    def __init__(self, window: int) -> None:
        if isinstance(window, bool) or not isinstance(window, int) or window <= 1:
            raise ValueError("realized volatility window must be an integer greater than one")
        self.window = window
        self.required_closes = window + 1
        self.feature_id = FeatureId(f"volatility.realized_log_return.{window}d")
        self.metadata = FeatureMetadata(
            feature_id=self.feature_id,
            feature_version="1.0.0",
            feature_name=f"{window}-day realized log-return volatility",
            description=(
                f"Sample standard deviation (ddof=1) of {window} consecutive daily log returns."
            ),
            category=FeatureCategory.VOLATILITY,
            output_type=FeatureValueType.NUMERIC,
            output_unit="daily_decimal_volatility",
            dependencies=(),
            required_market_fields=("close",),
            lookback_count=self.required_closes,
            warmup_count=self.required_closes,
            window_semantics=WindowSemantics.CONSECUTIVE_DAILY_OBSERVATIONS,
            stateful=True,
            frequency="1d",
            missing_data_policy=MissingDataPolicy.REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS,
            availability_policy=AvailabilityPolicy.MAXIMUM_INPUT_AVAILABILITY,
            numerical_dtype="float64",
            numerical_tolerance_profile="float64_relative_1e-12_absolute_1e-14",
            implementation_reference="features.volatility.realized.RealizedVolatilityFeature",
            formula_reference=f"stage-5:F04:{window}d",
        )

    def initialize(self, observation: FeatureObservation) -> RealizedVolatilityState:
        return RealizedVolatilityState(
            self.window,
            RollingVariance(self.window, ddof=1),
            RingBuffer(2),
            deque(maxlen=self.required_closes),
            deque(maxlen=self.required_closes),
        )

    def update(
        self,
        observation: FeatureObservation,
        dependencies: tuple[FeatureResult, ...],
        state: FeatureState | None,
    ) -> FeatureComputation:
        if dependencies or not isinstance(state, RealizedVolatilityState):
            raise ValueError("realized volatility requires its initialized state")
        close = observation.bar.close.amount
        if not isinstance(close, Decimal) or not close.is_finite() or close <= 0:
            return self._invalid(state, "CLOSE_INVALID", "close must be positive and finite")
        numeric = float(close)
        if not math.isfinite(numeric) or numeric <= 0:
            return self._invalid(
                state,
                "CLOSE_NOT_REPRESENTABLE",
                "close cannot be represented as positive finite float64",
                FeatureValidityStatus.NUMERICALLY_UNSTABLE,
            )
        previous_values = state.last_close.to_tuple()
        state.last_close.append(numeric, observation.context.observation_ts_ns.value)
        state.available_at_ns.append(observation.context.available_at_ns.value)
        state.source_record_ids.append(observation.source_record_id)
        if not previous_values:
            return self._warming(state)
        previous = previous_values[-1]
        log_return = math.log(numeric) - math.log(previous)
        if not math.isfinite(log_return):
            return self._invalid(
                state,
                "LOG_RETURN_NOT_FINITE",
                "daily log return is not finite",
                FeatureValidityStatus.NUMERICALLY_UNSTABLE,
            )
        operator_result = state.variance.update(
            log_return, observation.context.observation_ts_ns.value
        )
        if operator_result.status is OperatorStatus.WARMING_UP:
            return self._warming(state)
        if (
            operator_result.status is not OperatorStatus.VALID
            or operator_result.value is None
            or isinstance(operator_result.value, tuple)
        ):
            return self._invalid(
                state,
                "REALIZED_VARIANCE_INVALID",
                f"rolling variance returned {operator_result.status.value}",
                FeatureValidityStatus.NUMERICALLY_UNSTABLE,
            )
        value = math.sqrt(operator_result.value)
        if not math.isfinite(value):
            return self._invalid(
                state,
                "REALIZED_VOLATILITY_NOT_FINITE",
                "realized volatility is not finite",
                FeatureValidityStatus.NUMERICALLY_UNSTABLE,
            )
        return FeatureComputation(
            value,
            FeatureValidity(FeatureValidityStatus.VALID),
            self.required_closes,
            self.required_closes,
            self.required_closes,
            state,
            available_at_ns=TimestampNs(max(state.available_at_ns)),
            input_record_ids=tuple(state.source_record_ids),
        )

    def _warming(self, state: RealizedVolatilityState) -> FeatureComputation:
        observed = len(state.available_at_ns)
        return FeatureComputation(
            None,
            FeatureValidity(
                FeatureValidityStatus.WARMING_UP,
                "REALIZED_VOLATILITY_WARMING_UP",
                f"{self.required_closes} consecutive daily closes are required",
            ),
            observed,
            self.required_closes,
            observed,
            state,
            available_at_ns=(
                TimestampNs(max(state.available_at_ns)) if state.available_at_ns else None
            ),
            input_record_ids=tuple(state.source_record_ids),
        )

    def _invalid(
        self,
        state: RealizedVolatilityState,
        reason_code: str,
        reason: str,
        status: FeatureValidityStatus = FeatureValidityStatus.INVALID_INPUT,
    ) -> FeatureComputation:
        state.variance.reset()
        state.last_close.clear()
        state.available_at_ns.clear()
        state.source_record_ids.clear()
        return FeatureComputation(
            None, FeatureValidity(status, reason_code, reason), 0, self.required_closes, 0, state
        )

    def restore_state(self, snapshot: FeatureStateSnapshot) -> RealizedVolatilityState:
        values = dict(snapshot.scalar_state)
        window = values.get("window")
        if window != self.window or len(snapshot.operator_snapshots) != 2:
            raise ValueError("realized volatility snapshot window mismatch")
        variance = RollingVariance.from_snapshot(snapshot.operator_snapshots[0])
        ring_snapshot = snapshot.operator_snapshots[1]
        if (
            ring_snapshot.operator_type != "ring_buffer"
            or ring_snapshot.operator_version != "1.0.0"
        ):
            raise ValueError("realized volatility close-buffer snapshot is incompatible")
        params = dict(ring_snapshot.parameters)
        state = dict(ring_snapshot.state)
        ring = RingBuffer.from_snapshot(
            RingBufferSnapshot(
                int(state["schema_version"]),
                int(params["capacity"]),
                tuple(float(value) for value in state["values"]),
                tuple(state["timestamps_ns"]),
            )
        )
        availability_json = values.get("available_at_ns_json")
        records_json = values.get("source_record_ids_json")
        if not isinstance(availability_json, str) or not isinstance(records_json, str):
            raise ValueError("realized volatility snapshot is missing lineage")
        availability = json.loads(availability_json)
        records = json.loads(records_json)
        return RealizedVolatilityState(
            self.window,
            variance,
            ring,
            deque((int(value) for value in availability), maxlen=self.required_closes),
            deque((str(value) for value in records), maxlen=self.required_closes),
        )


class AnnualizedRealizedVolatilityFeature:
    """Annualized derivative of an already-daily realized volatility feature."""

    implementation_version = "1.0.0"
    reference_id = "stage-5-reference:annualized-realized-volatility-v1"

    def __init__(self, window: int) -> None:
        self.window = window
        self.feature_id = FeatureId(f"volatility.realized_annualized.{window}d")
        dependency = FeatureId(f"volatility.realized_log_return.{window}d")
        self.metadata = FeatureMetadata(
            feature_id=self.feature_id,
            feature_version="1.0.0",
            feature_name=f"{window}-day annualized realized volatility",
            description="Daily realized volatility multiplied by sqrt(365.25), exactly once.",
            category=FeatureCategory.VOLATILITY,
            output_type=FeatureValueType.NUMERIC,
            output_unit="annualized_decimal_volatility",
            dependencies=(FeatureDependency(dependency, "1.0.0"),),
            required_market_fields=(),
            lookback_count=window + 1,
            warmup_count=window + 1,
            window_semantics=WindowSemantics.CONSECUTIVE_DAILY_OBSERVATIONS,
            stateful=False,
            frequency="1d",
            missing_data_policy=MissingDataPolicy.REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS,
            availability_policy=AvailabilityPolicy.MAXIMUM_INPUT_AVAILABILITY,
            numerical_dtype="float64",
            numerical_tolerance_profile="float64_relative_1e-12_absolute_1e-14",
            implementation_reference="features.volatility.realized.AnnualizedRealizedVolatilityFeature",
            formula_reference=f"stage-5:F05:{window}d",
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
            raise ValueError("annualized realized volatility requires one dependency")
        dependency = dependencies[0]
        expected_id = FeatureId(f"volatility.realized_log_return.{self.window}d")
        if dependency.feature_id != expected_id:
            raise ValueError("annualized volatility dependency identifier mismatch")
        if not dependency.validity.is_valid or dependency.value is None:
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.DEPENDENCY_INVALID,
                    "DAILY_RV_UNAVAILABLE",
                    "daily realized volatility is not valid",
                ),
                0,
                self.window + 1,
                0,
                None,
            )
        value = float(dependency.value) * math.sqrt(365.25)
        if not math.isfinite(value):
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.NUMERICALLY_UNSTABLE,
                    "ANNUALIZED_RV_NOT_FINITE",
                    "annualized realized volatility is not finite",
                ),
                0,
                self.window + 1,
                0,
                None,
            )
        return FeatureComputation(
            value,
            FeatureValidity(FeatureValidityStatus.VALID),
            self.window + 1,
            self.window + 1,
            self.window + 1,
            None,
        )

    def restore_state(self, snapshot: FeatureStateSnapshot) -> FeatureState:
        raise ValueError("stateless annualized volatility has no restorable state")
