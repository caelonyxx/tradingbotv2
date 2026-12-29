"""Pure LONG/FLAT 28-day momentum strategy."""

from decimal import Decimal

from momentum_research_lab.domain.enums import MarketDataInterval, SignalDirection
from momentum_research_lab.domain.identifiers import StrategyId
from momentum_research_lab.domain.signals import StrategySignal
from momentum_research_lab.features.identifiers import FeatureId
from momentum_research_lab.features.metadata import FeatureDependency
from momentum_research_lab.features.validity import FeatureValidityStatus
from momentum_research_lab.strategies.context import StrategyContext
from momentum_research_lab.strategies.metadata import (
    StrategyAvailabilityPolicy,
    StrategyDeterminism,
    StrategyMetadata,
    StrategyMissingDataPolicy,
)
from momentum_research_lab.strategies.momentum_28d.timing import next_daily_open_at_or_after
from momentum_research_lab.strategies.results import StrategyDecision
from momentum_research_lab.strategies.validation import StrategyInputError

MOMENTUM_FEATURE_ID = FeatureId("momentum.close_return.28d")
MOMENTUM_FEATURE_VERSION = "1.0.0"


class Momentum28Strategy:
    metadata = StrategyMetadata(
        strategy_id=StrategyId("momentum_28d"),
        strategy_version="1.0.0",
        strategy_name="28-day LONG/FLAT momentum",
        description=(
            "LONG when the current Decimal close exceeds the close 28 daily intervals earlier; "
            "otherwise valid FLAT."
        ),
        required_features=(
            FeatureDependency(MOMENTUM_FEATURE_ID, MOMENTUM_FEATURE_VERSION),
        ),
        compatible_instrument_types=("SPOT",),
        allowed_intervals=(MarketDataInterval.ONE_DAY,),
        allowed_quote_currencies=("USDT",),
        availability_policy=StrategyAvailabilityPolicy.AFTER_ALL_REQUIRED_FEATURES,
        missing_data_policy=StrategyMissingDataPolicy.RETURN_INVALID_DECISION,
        determinism=StrategyDeterminism.DETERMINISTIC,
    )
    implementation_version = "1.0.0"
    reference_id = "momentum_28d_decimal_reference_v1"

    def evaluate(
        self,
        context: StrategyContext,
        parameters: tuple[tuple[str, object], ...],
        parameter_hash: str,
    ) -> StrategyDecision:
        values = dict(parameters)
        expected_execution = next_daily_open_at_or_after(context.decision_ts_ns)
        if context.eligible_execution_ts_ns != expected_execution:
            raise StrategyInputError(
                "decision must be eligible at the first UTC daily open not earlier "
                "than availability"
            )
        if (
            values.get("lookback_period") != 28
            or values.get("long_threshold") != Decimal("0")
            or values.get("decision_interval") != "1d"
            or values.get("missing_data_policy") != "REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS"
        ):
            raise StrategyInputError("reference momentum parameters do not match Stage 1 contract")

        feature = context.feature_result(MOMENTUM_FEATURE_ID, MOMENTUM_FEATURE_VERSION)
        if feature is None:
            raise StrategyInputError("required 28-day momentum feature result is missing")

        common = {
            "strategy_id": self.metadata.strategy_id,
            "strategy_version": self.metadata.strategy_version,
            "instrument_id": context.instrument_id,
            "venue_id": context.venue_id,
            "decision_ts_ns": context.decision_ts_ns,
            "eligible_execution_ts_ns": context.eligible_execution_ts_ns,
            "feature_result_id": feature.feature_result_id,
            "dataset_id": context.dataset_id,
            "dataset_revision_id": context.dataset_revision_id,
            "instrument_metadata_revision": context.instrument_metadata_revision,
            "universe_revision": context.universe_revision,
            "parameter_hash": parameter_hash,
            "configuration_hash": context.configuration_hash,
            "causation_event_id": context.causation_event_id,
        }
        if not feature.validity.is_valid:
            return StrategyDecision.create(
                **common,
                signal=None,
                momentum_value=None,
                exact_sign=None,
                validity_status=feature.validity.status,
                validity_reason_code=feature.validity.reason_code,
                validity_reason=feature.validity.reason,
                decision_reason="REQUIRED_MOMENTUM_FEATURE_INVALID",
            )

        if (
            isinstance(feature.value, bool)
            or not isinstance(feature.value, (int, float))
            or feature.exact_sign is None
        ):
            raise StrategyInputError(
                "valid 28-day momentum feature must contain a numeric value and exact Decimal sign"
            )
        direction = SignalDirection.LONG if feature.exact_sign == 1 else SignalDirection.FLAT
        signal = StrategySignal(
            strategy_id=self.metadata.strategy_id,
            strategy_version=self.metadata.strategy_version,
            instrument_id=context.instrument_id,
            decision_ts_ns=context.decision_ts_ns,
            signal_direction=direction,
            valid=True,
            signal_value=None,
            source_feature_refs=(feature.feature_result_id,),
        )
        return StrategyDecision.create(
            **common,
            signal=signal,
            momentum_value=float(feature.value),
            exact_sign=feature.exact_sign,
            validity_status=FeatureValidityStatus.VALID,
            validity_reason_code=None,
            validity_reason=None,
            decision_reason=(
                "EXACT_DECIMAL_CLOSE_GREATER_THAN_28D_PRIOR" if feature.exact_sign == 1
                else "EXACT_DECIMAL_CLOSE_NOT_GREATER_THAN_28D_PRIOR"
            ),
        )
