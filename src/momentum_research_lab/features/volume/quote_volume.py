"""Quote-volume features with causal prior-only anomaly references."""

from __future__ import annotations

import json
import math
from collections import deque
from dataclasses import dataclass
from decimal import Decimal

from momentum_research_lab.computation.operators.rolling_mean import RollingMean
from momentum_research_lab.computation.operators.rolling_variance import RollingVariance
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
    FeatureMetadata,
    FeatureValueType,
    MissingDataPolicy,
    WindowSemantics,
)
from momentum_research_lab.features.operator_features import RollingMarketFieldFeature
from momentum_research_lab.features.results import FeatureResult
from momentum_research_lab.features.validity import FeatureValidity, FeatureValidityStatus


class QuoteLogVolumeFeature:
    """Natural log of one plus canonical quote-currency volume."""

    feature_id = FeatureId("volume.quote_log.1d")
    implementation_version = "1.0.0"
    reference_id = "stage-5-reference:quote-log-volume-v1"
    metadata = FeatureMetadata(
        feature_id=feature_id,
        feature_version="1.0.0",
        feature_name="Log quote volume",
        description="Natural logarithm of one plus completed daily quote-currency volume.",
        category=FeatureCategory.VOLUME,
        output_type=FeatureValueType.NUMERIC,
        output_unit="log_quote_currency_volume",
        dependencies=(),
        required_market_fields=("quote_volume",),
        lookback_count=1,
        warmup_count=1,
        window_semantics=WindowSemantics.NONE,
        stateful=False,
        frequency="1d",
        missing_data_policy=MissingDataPolicy.REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS,
        availability_policy=AvailabilityPolicy.MAXIMUM_INPUT_AVAILABILITY,
        numerical_dtype="float64",
        numerical_tolerance_profile="float64_relative_1e-12_absolute_1e-14",
        implementation_reference="features.volume.quote_volume.QuoteLogVolumeFeature",
        formula_reference="stage-5:F10",
    )

    def initialize(self, observation: FeatureObservation) -> None:
        return None

    def update(
        self,
        observation: FeatureObservation,
        dependencies: tuple[FeatureResult, ...],
        state: FeatureState | None,
    ) -> FeatureComputation:
        if dependencies or state is not None:
            raise ValueError("log quote volume is a stateless source feature")
        volume = observation.bar.quote_volume
        if not isinstance(volume, Decimal) or not volume.is_finite() or volume < 0:
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.INVALID_INPUT,
                    "QUOTE_VOLUME_INVALID",
                    "quote volume must be present, finite and nonnegative",
                ),
                0,
                1,
                0,
                None,
            )
        numeric = float(volume)
        value = math.log1p(numeric)
        if not math.isfinite(numeric) or not math.isfinite(value):
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.NUMERICALLY_UNSTABLE,
                    "QUOTE_VOLUME_LOG_UNSTABLE",
                    "quote volume log conversion is not finite in float64",
                ),
                0,
                1,
                0,
                None,
            )
        return FeatureComputation(
            value,
            FeatureValidity(FeatureValidityStatus.VALID),
            1,
            1,
            1,
            None,
        )

    def restore_state(self, snapshot: FeatureStateSnapshot) -> FeatureState:
        raise ValueError("stateless quote log volume has no restorable state")


def create_quote_mean_feature(window: int) -> RollingMarketFieldFeature:
    return RollingMarketFieldFeature(
        feature_id=f"volume.quote_mean.{window}d",
        name=f"{window}-day mean quote volume",
        description=(
            f"Arithmetic mean of the latest {window} consecutive quote-volume observations."
        ),
        category=FeatureCategory.VOLUME,
        field="quote_volume",
        window=window,
        unit="quote_currency",
        operator_kind="mean",
        formula_reference=f"stage-5:F11:{window}d",
        nonnegative=True,
    )


def create_quote_median_feature(window: int) -> RollingMarketFieldFeature:
    return RollingMarketFieldFeature(
        feature_id=f"volume.quote_median.{window}d",
        name=f"{window}-day median quote volume",
        description=(
            f"Exact linear-interpolated median of the latest {window} consecutive "
            "quote-volume observations."
        ),
        category=FeatureCategory.VOLUME,
        field="quote_volume",
        window=window,
        unit="quote_currency",
        operator_kind="median",
        formula_reference=f"stage-5:F12:{window}d",
        nonnegative=True,
    )


@dataclass(slots=True)
class VolumeAnomalyState:
    mean: RollingMean
    variance: RollingVariance
    available_at_ns: deque[int]
    source_record_ids: deque[str]

    def __post_init__(self) -> None:
        if self.mean.window_size != 30 or self.variance.window_size != 30:
            raise ValueError("quote-volume anomaly operators must use a 30-observation window")
        if self.variance.ddof != 1:
            raise ValueError("quote-volume anomaly variance must use sample ddof=1")
        if self.available_at_ns.maxlen != 30 or self.source_record_ids.maxlen != 30:
            raise ValueError("quote-volume anomaly lineage capacity must be 30")
        if len(self.available_at_ns) != len(self.source_record_ids):
            raise ValueError("quote-volume anomaly lineage histories must align")

    def snapshot(self) -> FeatureStateSnapshot:
        return FeatureStateSnapshot(
            1,
            (self.mean.snapshot(), self.variance.snapshot()),
            (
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


class QuoteVolumeAnomalyFeature:
    """Current log-volume z-score against the previous 30 observations only."""

    feature_id = FeatureId("volume.quote_log_zscore.30d")
    implementation_version = "1.0.0"
    reference_id = "stage-5-reference:quote-volume-anomaly-v1"
    metadata = FeatureMetadata(
        feature_id=feature_id,
        feature_version="1.0.0",
        feature_name="Causal quote-volume log z-score",
        description="Current log quote volume standardized against the prior 30 observations only.",
        category=FeatureCategory.VOLUME,
        output_type=FeatureValueType.NUMERIC,
        output_unit="z_score",
        dependencies=(),
        required_market_fields=("quote_volume",),
        lookback_count=31,
        warmup_count=31,
        window_semantics=WindowSemantics.CONSECUTIVE_DAILY_OBSERVATIONS,
        stateful=True,
        frequency="1d",
        missing_data_policy=MissingDataPolicy.REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS,
        availability_policy=AvailabilityPolicy.MAXIMUM_INPUT_AVAILABILITY,
        numerical_dtype="float64",
        numerical_tolerance_profile="float64_relative_1e-12_absolute_1e-14",
        implementation_reference="features.volume.quote_volume.QuoteVolumeAnomalyFeature",
        formula_reference="stage-5:F13",
    )

    def initialize(self, observation: FeatureObservation) -> VolumeAnomalyState:
        return VolumeAnomalyState(
            RollingMean(30),
            RollingVariance(30, ddof=1),
            deque(maxlen=30),
            deque(maxlen=30),
        )

    def update(
        self,
        observation: FeatureObservation,
        dependencies: tuple[FeatureResult, ...],
        state: FeatureState | None,
    ) -> FeatureComputation:
        if dependencies or not isinstance(state, VolumeAnomalyState):
            raise ValueError("quote-volume anomaly requires its own initialized state")
        volume = observation.bar.quote_volume
        if not isinstance(volume, Decimal) or not volume.is_finite() or volume < 0:
            return self._invalid(
                state, "QUOTE_VOLUME_INVALID", "quote volume must be finite and nonnegative"
            )
        current = math.log1p(float(volume))
        if not math.isfinite(current):
            return self._invalid(
                state,
                "QUOTE_VOLUME_LOG_UNSTABLE",
                "log quote volume is not finite in float64",
                FeatureValidityStatus.NUMERICALLY_UNSTABLE,
            )
        prior_count = len(state.available_at_ns)
        prior_ids = tuple(state.source_record_ids)
        prior_availability = tuple(state.available_at_ns)
        if prior_count < 30:
            state.mean.update(current, observation.context.observation_ts_ns.value)
            state.variance.update(current, observation.context.observation_ts_ns.value)
            state.available_at_ns.append(observation.context.available_at_ns.value)
            state.source_record_ids.append(observation.source_record_id)
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.WARMING_UP,
                    "PRIOR_VOLUME_WINDOW_INCOMPLETE",
                    "30 prior valid quote-volume observations are required",
                ),
                prior_count + 1,
                31,
                prior_count + 1,
                state,
                available_at_ns=TimestampNs(
                    max((*prior_availability, observation.context.available_at_ns.value))
                ),
                input_record_ids=(*prior_ids, observation.source_record_id),
            )
        mean_result = state.mean.current()
        standard_deviation = state.variance.standard_deviation
        if (
            mean_result.status is not OperatorStatus.VALID
            or mean_result.value is None
            or isinstance(mean_result.value, tuple)
            or standard_deviation is None
            or isinstance(standard_deviation, tuple)
            or standard_deviation == 0
            or not math.isfinite(standard_deviation)
        ):
            return self._invalid(
                state,
                "PRIOR_VOLUME_STANDARD_DEVIATION_DEGENERATE",
                "prior 30 log quote-volume observations have zero or invalid sample deviation",
                FeatureValidityStatus.NUMERICALLY_UNSTABLE,
            )
        value = (current - mean_result.value) / standard_deviation
        state.mean.update(current, observation.context.observation_ts_ns.value)
        state.variance.update(current, observation.context.observation_ts_ns.value)
        state.available_at_ns.append(observation.context.available_at_ns.value)
        state.source_record_ids.append(observation.source_record_id)
        if not math.isfinite(value):
            return self._invalid(
                state,
                "VOLUME_ZSCORE_NOT_FINITE",
                "quote-volume anomaly z-score is not finite",
                FeatureValidityStatus.NUMERICALLY_UNSTABLE,
            )
        return FeatureComputation(
            value,
            FeatureValidity(FeatureValidityStatus.VALID),
            31,
            31,
            31,
            state,
            available_at_ns=TimestampNs(
                max((*prior_availability, observation.context.available_at_ns.value))
            ),
            input_record_ids=(*prior_ids, observation.source_record_id),
        )

    @staticmethod
    def _invalid(
        state: VolumeAnomalyState,
        reason_code: str,
        reason: str,
        status: FeatureValidityStatus = FeatureValidityStatus.INVALID_INPUT,
    ) -> FeatureComputation:
        state.mean.reset()
        state.variance.reset()
        state.available_at_ns.clear()
        state.source_record_ids.clear()
        return FeatureComputation(
            None, FeatureValidity(status, reason_code, reason), 0, 31, 0, state
        )

    def restore_state(self, snapshot: FeatureStateSnapshot) -> VolumeAnomalyState:
        if len(snapshot.operator_snapshots) != 2:
            raise ValueError("volume anomaly snapshot requires mean and variance operators")
        values = dict(snapshot.scalar_state)
        availability_json = values.get("available_at_ns_json")
        records_json = values.get("source_record_ids_json")
        if not isinstance(availability_json, str) or not isinstance(records_json, str):
            raise ValueError("volume anomaly snapshot is missing lineage")
        availability = json.loads(availability_json)
        records = json.loads(records_json)
        if not isinstance(availability, list) or not isinstance(records, list):
            raise ValueError("volume anomaly snapshot lineage must be lists")
        return VolumeAnomalyState(
            RollingMean.from_snapshot(snapshot.operator_snapshots[0]),
            RollingVariance.from_snapshot(snapshot.operator_snapshots[1]),
            deque((int(value) for value in availability), maxlen=30),
            deque((str(value) for value in records), maxlen=30),
        )
