"""Golden and causality tests for the Stage 1 28-day LONG/FLAT strategy."""

from decimal import Decimal

import pytest

from momentum_research_lab.domain.enums import MarketDataInterval, SignalDirection
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    InstrumentId,
    RunId,
    StrategyId,
    VenueId,
)
from momentum_research_lab.domain.primitives import Currency, TimestampNs
from momentum_research_lab.features.metadata import FeatureValueType
from momentum_research_lab.features.parameters import FeatureParameterSchema
from momentum_research_lab.features.price.momentum import Momentum28Feature
from momentum_research_lab.features.registry import FeatureRegistry
from momentum_research_lab.features.results import FeatureResult
from momentum_research_lab.features.validity import FeatureValidity, FeatureValidityStatus
from momentum_research_lab.strategies.context import StrategyContext
from momentum_research_lab.strategies.momentum_28d.config import MOMENTUM_28D_PARAMETER_SCHEMA
from momentum_research_lab.strategies.momentum_28d.reference import (
    calculate_momentum_28d_reference,
)
from momentum_research_lab.strategies.momentum_28d.strategy import (
    MOMENTUM_FEATURE_ID,
    MOMENTUM_FEATURE_VERSION,
    Momentum28Strategy,
)
from momentum_research_lab.strategies.momentum_28d.timing import (
    next_daily_open_at_or_after,
)
from momentum_research_lab.strategies.registry import StrategyRegistry
from momentum_research_lab.strategies.validation import StrategyInputError

PARAMETERS = (
    ("lookback_period", 28),
    ("long_threshold", Decimal("0")),
    ("decision_interval", "1d"),
    ("missing_data_policy", "REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS"),
)
HASH = "c" * 64
CONFIG_HASH = "a" * 64
DATASET = DatasetId("daily-bars")
REVISION = DatasetRevisionId("revision-a")
INSTRUMENT = InstrumentId("BTCUSDT")
VENUE = VenueId("binance_spot")
DAY_NS = 86_400_000_000_000
DECISION_NS = TimestampNs(29 * DAY_NS + 5)


def feature_result(
    *,
    sign: int | None,
    value: float | None,
    status: FeatureValidityStatus = FeatureValidityStatus.VALID,
) -> FeatureResult:
    valid = status is FeatureValidityStatus.VALID
    return FeatureResult.create(
        feature_id=MOMENTUM_FEATURE_ID,
        feature_version=MOMENTUM_FEATURE_VERSION,
        instrument_id=INSTRUMENT,
        venue_id=VENUE,
        interval=MarketDataInterval.ONE_DAY,
        observation_ts_ns=TimestampNs(29 * DAY_NS),
        available_at_ns=DECISION_NS,
        computed_at_ns=DECISION_NS,
        value=value if valid else None,
        value_type=FeatureValueType.NUMERIC,
        unit="decimal_return",
        validity=FeatureValidity(status)
        if valid
        else FeatureValidity(
            status, "WARMUP_INCOMPLETE", "29 consecutive closes are not available"
        ),
        parameter_hash="b" * 64,
        configuration_hash=CONFIG_HASH,
        numerical_policy_version="numeric-v1",
        implementation_version="1.0.0",
        dataset_id=DATASET,
        dataset_revision_id=REVISION,
        lineage_digest="d" * 64,
        input_count=29,
        warmup_required=29,
        warmup_observed=29 if valid else 0,
        exact_sign=sign if valid else None,
    )


def context(result: FeatureResult) -> StrategyContext:
    return StrategyContext(
        strategy_id=StrategyId("momentum_28d"),
        strategy_version="1.0.0",
        instrument_id=INSTRUMENT,
        venue_id=VENUE,
        interval=MarketDataInterval.ONE_DAY,
        quote_currency=Currency("USDT"),
        instrument_type="SPOT",
        decision_ts_ns=DECISION_NS,
        eligible_execution_ts_ns=TimestampNs(30 * DAY_NS),
        feature_results=(result,),
        dataset_id=DATASET,
        dataset_revision_id=REVISION,
        instrument_metadata_revision="metadata-rev-1",
        universe_revision="universe-rev-1",
        configuration_hash=CONFIG_HASH,
        run_id=RunId("strategy-run"),
        causation_event_id="bar-close-event-29",
    )


@pytest.mark.parametrize(
    ("sign", "value", "expected"),
    [
        (1, 0.1, SignalDirection.LONG),
        (0, 0.0, SignalDirection.FLAT),
        (-1, -0.1, SignalDirection.FLAT),
    ],
)
def test_reference_strategy_exact_long_flat_threshold(sign, value, expected) -> None:
    decision = Momentum28Strategy().evaluate(
        context(feature_result(sign=sign, value=value)), PARAMETERS, HASH
    )
    assert decision.is_valid
    assert decision.signal_direction is expected
    assert decision.eligible_execution_ts_ns == TimestampNs(30 * DAY_NS)


def test_invalid_feature_is_not_converted_to_flat() -> None:
    result = feature_result(
        sign=None,
        value=None,
        status=FeatureValidityStatus.WARMING_UP,
    )
    decision = Momentum28Strategy().evaluate(context(result), PARAMETERS, HASH)
    assert not decision.is_valid
    assert decision.signal is None
    assert decision.signal_direction is None
    assert decision.validity_status is FeatureValidityStatus.WARMING_UP


def test_strategy_rejects_changed_formula_parameters() -> None:
    altered = tuple((key, 27 if key == "lookback_period" else value) for key, value in PARAMETERS)
    with pytest.raises(StrategyInputError):
        Momentum28Strategy().evaluate(context(feature_result(sign=1, value=0.1)), altered, HASH)


def test_strategy_context_rejects_future_or_unavailable_feature() -> None:
    result = feature_result(sign=1, value=0.1)
    future = FeatureResult.create(
        feature_id=result.feature_id,
        feature_version=result.feature_version,
        instrument_id=result.instrument_id,
        venue_id=result.venue_id,
        interval=result.interval,
        observation_ts_ns=TimestampNs(30 * DAY_NS),
        available_at_ns=TimestampNs(30 * DAY_NS),
        computed_at_ns=TimestampNs(30 * DAY_NS),
        value=0.1,
        value_type=result.value_type,
        unit=result.unit,
        validity=result.validity,
        parameter_hash=result.parameter_hash,
        configuration_hash=result.configuration_hash,
        numerical_policy_version=result.numerical_policy_version,
        implementation_version=result.implementation_version,
        dataset_id=result.dataset_id,
        dataset_revision_id=result.dataset_revision_id,
        lineage_digest=result.lineage_digest,
        input_count=29,
        warmup_required=29,
        warmup_observed=29,
        exact_sign=1,
    )
    with pytest.raises(ValueError, match="future observation"):
        context(future)


def test_independent_decimal_reference_golden_and_warmup() -> None:
    warming = calculate_momentum_28d_reference([Decimal("100")] * 28)
    assert warming.validity_status is FeatureValidityStatus.WARMING_UP
    assert warming.momentum is None
    positive = calculate_momentum_28d_reference([Decimal("100")] * 28 + [Decimal("110")])
    assert positive.validity_status is FeatureValidityStatus.VALID
    assert positive.momentum == Decimal("0.1")
    assert positive.exact_sign == 1
    zero = calculate_momentum_28d_reference([Decimal("100")] * 29)
    assert zero.momentum == Decimal("0")
    assert zero.exact_sign == 0


def test_independent_reference_rejects_gap_and_invalid_prices() -> None:
    gap = calculate_momentum_28d_reference([Decimal("100")] * 28 + [None])
    assert gap.validity_status is FeatureValidityStatus.MISSING_OBSERVATION
    invalid = calculate_momentum_28d_reference([Decimal("100")] * 28 + [Decimal("-1")])
    assert invalid.validity_status is FeatureValidityStatus.INVALID_INPUT


def test_next_daily_open_boundary_is_causal_and_deterministic() -> None:
    boundary = TimestampNs(30 * DAY_NS)
    assert next_daily_open_at_or_after(boundary) == boundary
    assert next_daily_open_at_or_after(TimestampNs(boundary.value + 1)) == TimestampNs(
        boundary.value + DAY_NS
    )


def test_strategy_rejects_later_than_next_open_execution_eligibility() -> None:
    base = context(feature_result(sign=1, value=0.1))
    late = StrategyContext(
        **{
            field: getattr(base, field)
            for field in base.__dataclass_fields__
            if field != "eligible_execution_ts_ns"
        },
        eligible_execution_ts_ns=TimestampNs(31 * DAY_NS),
    )
    with pytest.raises(StrategyInputError, match="first UTC daily open"):
        Momentum28Strategy().evaluate(late, PARAMETERS, HASH)


def test_strategy_registry_validates_feature_and_parameter_contract() -> None:
    feature_registry = FeatureRegistry()
    feature_registry.register(Momentum28Feature(), FeatureParameterSchema())
    registry = StrategyRegistry(feature_registry)
    registry.register(
        Momentum28Strategy(),
        MOMENTUM_28D_PARAMETER_SCHEMA,
        dict(PARAMETERS),
    )
    decision = registry.evaluate(context(feature_result(sign=1, value=0.1)))
    assert decision.is_valid
    assert decision.signal_direction is SignalDirection.LONG


def test_next_daily_open_eligibility_uses_availability_ceil_semantics() -> None:
    from momentum_research_lab.strategies.momentum_28d.timing import (
        DAY_NS,
        next_daily_open_at_or_after,
    )

    assert next_daily_open_at_or_after(TimestampNs(0)) == TimestampNs(0)
    assert next_daily_open_at_or_after(TimestampNs(DAY_NS)) == TimestampNs(DAY_NS)
    assert next_daily_open_at_or_after(TimestampNs(DAY_NS + 1)) == TimestampNs(2 * DAY_NS)
    assert next_daily_open_at_or_after(TimestampNs(2 * DAY_NS - 1)) == TimestampNs(
        2 * DAY_NS
    )
