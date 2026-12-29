"""Exact-sign 28-day close momentum feature using the Stage 4 ring buffer."""

from __future__ import annotations

import json
import math
from collections import deque
from dataclasses import dataclass
from decimal import Decimal

from momentum_research_lab.computation.buffers.ring_buffer import (
    RingBuffer,
    RingBufferSnapshot,
)
from momentum_research_lab.computation.snapshots.operator_snapshot import OperatorSnapshot
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.features.base import (
    FeatureState,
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
from momentum_research_lab.features.window_state import PriceWindowState

LOOKBACK_PERIODS = 28
REQUIRED_CLOSES = LOOKBACK_PERIODS + 1
RING_BUFFER_VERSION = "1.0.0"


@dataclass(slots=True)
class Momentum28State:
    """Instrument-local numeric and exact-Decimal close history."""

    ring_buffer: RingBuffer
    decimal_closes: deque[str]
    available_at_ns: deque[int]
    source_record_ids: deque[str]

    def __post_init__(self) -> None:
        if self.ring_buffer.capacity != REQUIRED_CLOSES:
            raise ValueError("momentum ring buffer must have exactly 29 slots")
        if self.decimal_closes.maxlen != REQUIRED_CLOSES:
            raise ValueError("momentum Decimal history must have exactly 29 slots")
        if self.available_at_ns.maxlen != REQUIRED_CLOSES:
            raise ValueError("momentum availability history must have exactly 29 slots")
        if self.source_record_ids.maxlen != REQUIRED_CLOSES:
            raise ValueError("momentum source-record history must have exactly 29 slots")
        if (
            len(self.ring_buffer) != len(self.decimal_closes)
            or len(self.ring_buffer) != len(self.available_at_ns)
            or len(self.ring_buffer) != len(self.source_record_ids)
        ):
            raise ValueError("numeric, Decimal, availability and lineage histories must align")
        if any(not value for value in self.source_record_ids):
            raise ValueError("momentum source record IDs must be nonempty")
        if any(value < 0 for value in self.available_at_ns):
            raise ValueError("momentum input availability timestamps must be nonnegative")
        if any(
            not Decimal(value).is_finite() or Decimal(value) <= 0 for value in self.decimal_closes
        ):
            raise ValueError("momentum Decimal history must contain positive finite closes")

    def snapshot(self) -> FeatureStateSnapshot:
        buffer_snapshot = self.ring_buffer.snapshot()
        operator_snapshot = OperatorSnapshot.create(
            operator_type="ring_buffer",
            operator_version=RING_BUFFER_VERSION,
            parameters={"capacity": REQUIRED_CLOSES},
            state={
                "schema_version": buffer_snapshot.schema_version,
                "values": list(buffer_snapshot.values),
                "timestamps_ns": list(buffer_snapshot.timestamps_ns),
            },
        )
        return FeatureStateSnapshot(
            schema_version=1,
            operator_snapshots=(operator_snapshot,),
            scalar_state=(
                ("decimal_closes", "|".join(self.decimal_closes)),
                ("available_at_ns", "|".join(str(value) for value in self.available_at_ns)),
                (
                    "source_record_ids_json",
                    json.dumps(list(self.source_record_ids), separators=(",", ":")),
                ),
            ),
        )


class Momentum28Feature:
    """28-interval close return with an exact Decimal-derived direction sign."""

    metadata = FeatureMetadata(
        feature_id=FeatureId("momentum.close_return.28d"),
        feature_version="1.0.0",
        feature_name="28-day close momentum",
        description=(
            "Close-to-close return over 28 consecutive UTC daily intervals; "
            "exact Decimal comparison sign is retained for the strategy threshold."
        ),
        category=FeatureCategory.MOMENTUM,
        output_type=FeatureValueType.NUMERIC,
        output_unit="decimal_return",
        dependencies=(),
        required_market_fields=("close",),
        lookback_count=REQUIRED_CLOSES,
        warmup_count=REQUIRED_CLOSES,
        window_semantics=WindowSemantics.CONSECUTIVE_DAILY_OBSERVATIONS,
        stateful=True,
        frequency="1d",
        missing_data_policy=MissingDataPolicy.REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS,
        availability_policy=AvailabilityPolicy.MAXIMUM_INPUT_AVAILABILITY,
        numerical_dtype="float64",
        numerical_tolerance_profile="rel-1e-12_abs-1e-14",
        implementation_reference="momentum_research_lab.features.price.momentum.Momentum28Feature",
        formula_reference="Stage 1 02_QUANTITATIVE_SPECIFICATION.md §2; Stage 5 §6.1",
    )
    implementation_version = "1.0.0"
    reference_id = "momentum_28d_decimal_reference_v1"

    def initialize(self, observation: FeatureObservation) -> Momentum28State:
        del observation
        return Momentum28State(
            ring_buffer=RingBuffer(REQUIRED_CLOSES),
            decimal_closes=deque(maxlen=REQUIRED_CLOSES),
            available_at_ns=deque(maxlen=REQUIRED_CLOSES),
            source_record_ids=deque(maxlen=REQUIRED_CLOSES),
        )

    def update(
        self,
        observation: FeatureObservation,
        dependencies: tuple[FeatureResult, ...],
        state: FeatureState | None,
    ) -> FeatureComputation:
        if dependencies:
            raise ValueError("28-day momentum has no feature dependencies")
        if not isinstance(state, Momentum28State):
            raise ValueError("28-day momentum state must be initialized and compatible")

        current_availability = observation.context.available_at_ns.value
        result_availability = max(
            current_availability,
            max(state.available_at_ns, default=current_availability),
        )
        close = observation.bar.close.amount
        if not close.is_finite() or close <= 0:
            return self._invalid(
                FeatureValidityStatus.INVALID_INPUT,
                "CLOSE_NOT_POSITIVE_FINITE",
                "source close must be positive and finite",
                len(state.ring_buffer),
                TimestampNs(result_availability),
                tuple(state.source_record_ids) + (observation.source_record_id,),
            )

        close_float = float(close)
        if not math.isfinite(close_float) or close_float <= 0:
            return self._invalid(
                FeatureValidityStatus.NUMERICALLY_UNSTABLE,
                "CLOSE_NOT_FLOAT64_REPRESENTABLE",
                "source close cannot be represented as a positive finite float64",
                len(state.ring_buffer),
                TimestampNs(result_availability),
                tuple(state.source_record_ids) + (observation.source_record_id,),
            )

        state.ring_buffer.append(close_float, observation.context.observation_ts_ns.value)
        state.decimal_closes.append(str(close))
        state.available_at_ns.append(current_availability)
        state.source_record_ids.append(observation.source_record_id)

        observed = len(state.ring_buffer)
        result_availability = max(state.available_at_ns)
        if observed < REQUIRED_CLOSES:
            return FeatureComputation(
                value=None,
                validity=FeatureValidity(
                    FeatureValidityStatus.WARMING_UP,
                    "WARMUP_INCOMPLETE",
                    f"requires 29 contiguous closes; observed {observed}",
                ),
                input_count=observed,
                warmup_required=REQUIRED_CLOSES,
                warmup_observed=observed,
                state=state,
                available_at_ns=TimestampNs(result_availability),
                input_record_ids=tuple(state.source_record_ids),
            )

        values = state.ring_buffer.values()
        prior_float = float(values[0])
        current_float = float(values[-1])
        if not math.isfinite(prior_float) or prior_float <= 0:
            return self._invalid(
                FeatureValidityStatus.NUMERICALLY_UNSTABLE,
                "PRIOR_CLOSE_NOT_FLOAT64_REPRESENTABLE",
                "lookback close is not a positive finite float64",
                observed,
                TimestampNs(result_availability),
                tuple(state.source_record_ids),
            )
        momentum = current_float / prior_float - 1.0
        if not math.isfinite(momentum):
            return self._invalid(
                FeatureValidityStatus.NUMERICALLY_UNSTABLE,
                "MOMENTUM_OVERFLOW",
                "28-day return is not finite in float64",
                observed,
                TimestampNs(result_availability),
                tuple(state.source_record_ids),
            )

        prior_decimal = Decimal(state.decimal_closes[0])
        current_decimal = Decimal(state.decimal_closes[-1])
        exact_sign = (
            1 if current_decimal > prior_decimal else -1 if current_decimal < prior_decimal else 0
        )
        return FeatureComputation(
            value=momentum,
            validity=FeatureValidity(FeatureValidityStatus.VALID),
            input_count=REQUIRED_CLOSES,
            warmup_required=REQUIRED_CLOSES,
            warmup_observed=REQUIRED_CLOSES,
            state=state,
            exact_sign=exact_sign,
            available_at_ns=TimestampNs(result_availability),
            input_record_ids=tuple(state.source_record_ids),
        )

    def restore_state(self, snapshot: FeatureStateSnapshot) -> Momentum28State:
        if len(snapshot.operator_snapshots) != 1:
            raise ValueError("momentum snapshot must contain exactly one ring-buffer operator")
        operator = snapshot.operator_snapshots[0]
        if (
            operator.operator_type != "ring_buffer"
            or operator.operator_version != RING_BUFFER_VERSION
            or operator.parameters != {"capacity": REQUIRED_CLOSES}
        ):
            raise ValueError("incompatible momentum ring-buffer snapshot")
        state_values = operator.state
        if set(state_values) != {"schema_version", "values", "timestamps_ns"}:
            raise ValueError("invalid momentum ring-buffer snapshot state")
        values = tuple(float(value) for value in state_values["values"])
        timestamps = tuple(
            None if value is None else int(value) for value in state_values["timestamps_ns"]
        )
        ring_snapshot = RingBufferSnapshot(
            schema_version=int(state_values["schema_version"]),
            capacity=REQUIRED_CLOSES,
            values=values,
            timestamps_ns=timestamps,
        )
        scalar_state = dict(snapshot.scalar_state)
        encoded_closes = scalar_state.get("decimal_closes")
        if not isinstance(encoded_closes, str):
            raise ValueError("momentum snapshot is missing Decimal close history")
        encoded_availability = scalar_state.get("available_at_ns")
        if not isinstance(encoded_availability, str):
            raise ValueError("momentum snapshot is missing input availability history")
        encoded_record_ids = scalar_state.get("source_record_ids_json")
        if not isinstance(encoded_record_ids, str):
            raise ValueError("momentum snapshot is missing source record lineage")
        decimal_closes = deque(
            encoded_closes.split("|") if encoded_closes else [],
            maxlen=REQUIRED_CLOSES,
        )
        availability = deque(
            (int(value) for value in encoded_availability.split("|"))
            if encoded_availability
            else [],
            maxlen=REQUIRED_CLOSES,
        )
        decoded_record_ids = json.loads(encoded_record_ids)
        if not isinstance(decoded_record_ids, list) or any(
            not isinstance(value, str) or not value for value in decoded_record_ids
        ):
            raise ValueError("momentum snapshot source record lineage is invalid")
        source_record_ids = deque(decoded_record_ids, maxlen=REQUIRED_CLOSES)
        ring_buffer = RingBuffer.from_snapshot(ring_snapshot)
        return Momentum28State(ring_buffer, decimal_closes, availability, source_record_ids)

    def _invalid(
        self,
        status: FeatureValidityStatus,
        reason_code: str,
        reason: str,
        observed: int,
        available_at_ns: TimestampNs,
        input_record_ids: tuple[str, ...] = (),
    ) -> FeatureComputation:
        return FeatureComputation(
            value=None,
            validity=FeatureValidity(status, reason_code, reason),
            input_count=observed,
            warmup_required=REQUIRED_CLOSES,
            warmup_observed=0,
            state=self.initialize_empty_state(),
            available_at_ns=available_at_ns,
            input_record_ids=input_record_ids,
        )

    @staticmethod
    def initialize_empty_state() -> Momentum28State:
        return Momentum28State(
            ring_buffer=RingBuffer(REQUIRED_CLOSES),
            decimal_closes=deque(maxlen=REQUIRED_CLOSES),
            available_at_ns=deque(maxlen=REQUIRED_CLOSES),
            source_record_ids=deque(maxlen=REQUIRED_CLOSES),
        )


class MomentumWindowFeature:
    """Generic N-day close momentum for registered windows other than the 28D baseline."""

    implementation_version = "1.0.0"
    reference_id = "stage-5-reference:momentum-window-v1"

    def __init__(self, window: int) -> None:
        if isinstance(window, bool) or not isinstance(window, int) or window <= 0:
            raise ValueError("momentum window must be a positive integer")
        if window == LOOKBACK_PERIODS:
            raise ValueError("use Momentum28Feature for the reference 28-day strategy feature")
        self.window = window
        self.required_closes = window + 1
        self.feature_id = FeatureId(f"momentum.close_return.{window}d")
        self.metadata = FeatureMetadata(
            feature_id=self.feature_id,
            feature_version="1.0.0",
            feature_name=f"{window}-day close momentum",
            description=(
                f"Close-to-close simple return over exactly {window} contiguous daily intervals."
            ),
            category=FeatureCategory.MOMENTUM,
            output_type=FeatureValueType.NUMERIC,
            output_unit="decimal_return",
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
            implementation_reference="features.price.momentum.MomentumWindowFeature",
            formula_reference=f"stage-5:F03:{window}d",
        )

    def initialize(self, observation: FeatureObservation) -> PriceWindowState:
        return PriceWindowState(
            RingBuffer(self.required_closes),
            deque(maxlen=self.required_closes),
            deque(maxlen=self.required_closes),
            deque(maxlen=self.required_closes),
        )

    def update(
        self,
        observation: FeatureObservation,
        dependencies: tuple[FeatureResult, ...],
        state: FeatureState | None,
    ) -> FeatureComputation:
        if dependencies:
            raise ValueError("momentum window feature has no feature dependencies")
        if (
            not isinstance(state, PriceWindowState)
            or state.buffer.capacity != self.required_closes
        ):
            raise ValueError("momentum window state is incompatible with its configured period")
        close = observation.bar.close.amount
        if not isinstance(close, Decimal) or not close.is_finite() or close <= 0:
            return self._invalid(state, "CLOSE_NOT_POSITIVE_FINITE", "close must be positive and finite")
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
        if count < self.required_closes:
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.WARMING_UP,
                    "INSUFFICIENT_CLOSE_HISTORY",
                    f"{self.required_closes} consecutive daily closes are required",
                ),
                count,
                self.required_closes,
                count,
                state,
                available_at_ns=state.latest_availability,
                input_record_ids=tuple(state.source_record_ids),
            )
        previous = state.buffer.to_tuple()[0]
        current = state.buffer.to_tuple()[-1]
        value = current / previous - 1.0
        if not math.isfinite(value):
            return self._invalid(
                state,
                "MOMENTUM_NOT_FINITE",
                "momentum calculation produced a non-finite float64",
                FeatureValidityStatus.NUMERICALLY_UNSTABLE,
            )
        previous_decimal = Decimal(state.decimal_values[0])
        current_decimal = Decimal(state.decimal_values[-1])
        exact_sign = (
            1
            if current_decimal > previous_decimal
            else -1
            if current_decimal < previous_decimal
            else 0
        )
        return FeatureComputation(
            value,
            FeatureValidity(FeatureValidityStatus.VALID),
            self.required_closes,
            self.required_closes,
            self.required_closes,
            state,
            exact_sign=exact_sign,
            available_at_ns=state.latest_availability,
            input_record_ids=tuple(state.source_record_ids),
        )

    def _invalid(
        self,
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
            self.required_closes,
            0,
            state,
        )

    def restore_state(self, snapshot: FeatureStateSnapshot) -> PriceWindowState:
        state = PriceWindowState.restore(snapshot)
        if state.buffer.capacity != self.required_closes:
            raise ValueError("momentum window snapshot period mismatch")
        return state
