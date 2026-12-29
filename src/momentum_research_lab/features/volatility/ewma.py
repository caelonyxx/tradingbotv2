"""Zero-mean EWMA volatility with the specified 30-return seed."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from decimal import Decimal

from momentum_research_lab.computation.buffers.ring_buffer import RingBuffer, RingBufferSnapshot
from momentum_research_lab.computation.operators.ewma import EWMAMeanTreatment, EWMAVariance
from momentum_research_lab.computation.snapshots.operator_snapshot import OperatorSnapshot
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
    FeatureMetadata,
    FeatureValueType,
    MissingDataPolicy,
    WindowSemantics,
)
from momentum_research_lab.features.results import FeatureResult
from momentum_research_lab.features.validity import FeatureValidity, FeatureValidityStatus

INITIALIZATION_RETURNS = 30
EWMA_DECAY = 0.94


@dataclass(slots=True)
class EWMAVolatilityState:
    operator: EWMAVariance
    last_close: RingBuffer
    seed_squares: list[float]
    seeded: bool
    max_available_at_ns: int | None
    source_record_ids: list[str]

    def __post_init__(self) -> None:
        if self.operator.decay != EWMA_DECAY:
            raise ValueError("EWMA state decay does not match the registered feature")
        if self.operator.mean_treatment is not EWMAMeanTreatment.ZERO_MEAN:
            raise ValueError("EWMA state must use zero-mean treatment")
        if self.last_close.capacity != 1:
            raise ValueError("EWMA state requires one prior close")
        if len(self.seed_squares) > INITIALIZATION_RETURNS:
            raise ValueError("EWMA seed contains too many squared returns")
        if any(not math.isfinite(value) or value < 0 for value in self.seed_squares):
            raise ValueError("EWMA seed squares must be finite and nonnegative")
        if self.seeded != (len(self.seed_squares) == INITIALIZATION_RETURNS):
            raise ValueError("EWMA seeded flag and initialization count disagree")
        if self.max_available_at_ns is not None and self.max_available_at_ns < 0:
            raise ValueError("EWMA availability must be nonnegative")
        if any(not item for item in self.source_record_ids):
            raise ValueError("EWMA source record IDs must be nonempty")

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
            (self.operator.snapshot(), ring_snapshot),
            (
                ("seed_squares_json", json.dumps(self.seed_squares, separators=(",", ":"))),
                ("seeded", self.seeded),
                ("max_available_at_ns", self.max_available_at_ns),
                (
                    "source_record_ids_json",
                    json.dumps(self.source_record_ids, separators=(",", ":")),
                ),
            ),
        )


class ZeroMeanEWMAVolatilityFeature:
    """EWMA variance with h30 = mean(r²[1:30]) and lambda 0.94."""

    feature_id = FeatureId("volatility.ewma_zero_mean.0_94")
    implementation_version = "1.0.0"
    reference_id = "stage-5-reference:zero-mean-ewma-v1"
    metadata = FeatureMetadata(
        feature_id=feature_id,
        feature_version="1.0.0",
        feature_name="Zero-mean EWMA daily volatility",
        description=(
            "Square root of zero-mean EWMA variance seeded by the first 30 daily log returns."
        ),
        category=FeatureCategory.VOLATILITY,
        output_type=FeatureValueType.NUMERIC,
        output_unit="daily_decimal_volatility",
        dependencies=(),
        required_market_fields=("close",),
        lookback_count=31,
        warmup_count=31,
        window_semantics=WindowSemantics.CONSECUTIVE_DAILY_OBSERVATIONS,
        stateful=True,
        frequency="1d",
        missing_data_policy=MissingDataPolicy.REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS,
        availability_policy=AvailabilityPolicy.MAXIMUM_INPUT_AVAILABILITY,
        numerical_dtype="float64",
        numerical_tolerance_profile="float64_relative_1e-12_absolute_1e-14",
        implementation_reference="features.volatility.ewma.ZeroMeanEWMAVolatilityFeature",
        formula_reference="stage-5:F06",
    )

    def initialize(self, observation: FeatureObservation) -> EWMAVolatilityState:
        return EWMAVolatilityState(
            EWMAVariance(EWMA_DECAY, EWMAMeanTreatment.ZERO_MEAN),
            RingBuffer(1),
            [],
            False,
            None,
            [],
        )

    def update(
        self,
        observation: FeatureObservation,
        dependencies: tuple[FeatureResult, ...],
        state: FeatureState | None,
    ) -> FeatureComputation:
        if dependencies or not isinstance(state, EWMAVolatilityState):
            raise ValueError("EWMA volatility requires its initialized state")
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
        prior = state.last_close.to_tuple()
        state.last_close.append(numeric, observation.context.observation_ts_ns.value)
        state.max_available_at_ns = max(
            state.max_available_at_ns or 0, observation.context.available_at_ns.value
        )
        state.source_record_ids.append(observation.source_record_id)
        if not prior:
            return self._warming(state)
        log_return = math.log(numeric) - math.log(prior[-1])
        squared = log_return * log_return
        if not math.isfinite(squared):
            return self._invalid(
                state,
                "EWMA_RETURN_SQUARE_UNSTABLE",
                "squared log return is not finite",
                FeatureValidityStatus.NUMERICALLY_UNSTABLE,
            )
        if not state.seeded:
            state.seed_squares.append(squared)
            if len(state.seed_squares) < INITIALIZATION_RETURNS:
                return self._warming(state)
            initial_variance = math.fsum(state.seed_squares) / INITIALIZATION_RETURNS
            seeded = state.operator.seed_zero_mean_variance(
                initial_variance, observation.context.observation_ts_ns.value
            )
            state.seeded = True
            variance = seeded.value
        else:
            updated = state.operator.update(log_return, observation.context.observation_ts_ns.value)
            variance = updated.value
        if (
            variance is None
            or isinstance(variance, tuple)
            or not math.isfinite(variance)
            or variance < 0
        ):
            return self._invalid(
                state,
                "EWMA_VARIANCE_UNSTABLE",
                "EWMA variance is not finite and nonnegative",
                FeatureValidityStatus.NUMERICALLY_UNSTABLE,
            )
        value = math.sqrt(variance)
        return FeatureComputation(
            value,
            FeatureValidity(FeatureValidityStatus.VALID),
            len(state.source_record_ids),
            31,
            31,
            state,
            available_at_ns=TimestampNs(state.max_available_at_ns),
            input_record_ids=tuple(state.source_record_ids),
        )

    def _warming(self, state: EWMAVolatilityState) -> FeatureComputation:
        observed = min(len(state.source_record_ids), 31)
        return FeatureComputation(
            None,
            FeatureValidity(
                FeatureValidityStatus.WARMING_UP,
                "EWMA_INITIALIZATION_INCOMPLETE",
                "30 consecutive daily log returns are required before the first EWMA output",
            ),
            len(state.source_record_ids),
            31,
            observed,
            state,
            available_at_ns=(
                None
                if state.max_available_at_ns is None
                else TimestampNs(state.max_available_at_ns)
            ),
            input_record_ids=tuple(state.source_record_ids),
        )

    def _invalid(
        self,
        state: EWMAVolatilityState,
        reason_code: str,
        reason: str,
        status: FeatureValidityStatus = FeatureValidityStatus.INVALID_INPUT,
    ) -> FeatureComputation:
        state.operator.reset()
        state.last_close.clear()
        state.seed_squares.clear()
        state.seeded = False
        state.max_available_at_ns = None
        state.source_record_ids.clear()
        return FeatureComputation(
            None, FeatureValidity(status, reason_code, reason), 0, 31, 0, state
        )

    def restore_state(self, snapshot: FeatureStateSnapshot) -> EWMAVolatilityState:
        if len(snapshot.operator_snapshots) != 2:
            raise ValueError("EWMA snapshot requires variance operator and close buffer")
        values = dict(snapshot.scalar_state)
        seed_json = values.get("seed_squares_json")
        records_json = values.get("source_record_ids_json")
        if not isinstance(seed_json, str) or not isinstance(records_json, str):
            raise ValueError("EWMA snapshot is missing seed or source lineage")
        seed_squares = json.loads(seed_json)
        records = json.loads(records_json)
        if not isinstance(seed_squares, list) or not isinstance(records, list):
            raise ValueError("EWMA snapshot history must be JSON lists")
        ring_snapshot = snapshot.operator_snapshots[1]
        if (
            ring_snapshot.operator_type != "ring_buffer"
            or ring_snapshot.operator_version != "1.0.0"
        ):
            raise ValueError("EWMA close buffer snapshot type mismatch")
        params = dict(ring_snapshot.parameters)
        state_values = dict(ring_snapshot.state)
        ring = RingBuffer.from_snapshot(
            RingBufferSnapshot(
                int(state_values["schema_version"]),
                int(params["capacity"]),
                tuple(float(value) for value in state_values["values"]),
                tuple(state_values["timestamps_ns"]),
            )
        )
        return EWMAVolatilityState(
            EWMAVariance.from_snapshot(snapshot.operator_snapshots[0]),
            ring,
            [float(value) for value in seed_squares],
            bool(values["seeded"]),
            None if values["max_available_at_ns"] is None else int(values["max_available_at_ns"]),
            [str(value) for value in records],
        )
