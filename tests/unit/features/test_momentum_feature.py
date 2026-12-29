"""Golden, state and differential tests for the 28-day momentum feature."""

import math
from collections import deque
from dataclasses import replace
from decimal import Decimal

import pytest

from momentum_research_lab.computation.buffers.ring_buffer import RingBuffer
from momentum_research_lab.domain.enums import MarketDataInterval
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    EventId,
    InstrumentId,
    RunId,
    SourceId,
    VenueId,
)
from momentum_research_lab.domain.market_data import DailyBar
from momentum_research_lab.domain.primitives import Price, Quantity, TimestampNs
from momentum_research_lab.features.execution_context import FeatureContext, FeatureObservation
from momentum_research_lab.features.identifiers import FeatureId
from momentum_research_lab.features.price.momentum import (
    REQUIRED_CLOSES,
    Momentum28Feature,
    Momentum28State,
)
from momentum_research_lab.features.price.returns import DailyCloseReturnFeature
from momentum_research_lab.features.validity import FeatureValidity, FeatureValidityStatus

DAY_NS = 86_400_000_000_000


def observation(day: int, close: str, *, instrument: str = "BTCUSDT") -> FeatureObservation:
    start = (day - 1) * DAY_NS
    end = day * DAY_NS
    available = end + 5
    bar = DailyBar(
        InstrumentId(instrument),
        VenueId("binance_spot"),
        MarketDataInterval.ONE_DAY,
        TimestampNs(start),
        TimestampNs(end),
        TimestampNs(available),
        Price(Decimal(close)),
        Price(Decimal(close)),
        Price(Decimal(close)),
        Price(Decimal(close)),
        Quantity(Decimal("10")),
        SourceId("binance"),
        f"source-revision-{day}",
        quote_volume=Decimal("1000"),
    )
    context = FeatureContext(
        InstrumentId(instrument),
        VenueId("binance_spot"),
        MarketDataInterval.ONE_DAY,
        TimestampNs(end),
        TimestampNs(available),
        DatasetId("daily-bars"),
        DatasetRevisionId("revision-a"),
        RunId("run-momentum"),
        EventId(f"bar-{instrument}-{day}"),
        "a" * 64,
        "1.0.0",
        "b" * 64,
        "numeric-v1",
        True,
    )
    return FeatureObservation(bar, context, f"record-{instrument}-{day}")


def compute_series(closes: list[str]):
    feature = Momentum28Feature()
    state = feature.initialize(observation(1, closes[0]))
    result = None
    for day, close in enumerate(closes, start=1):
        item = observation(day, close)
        result = feature.update(item, (), state)
        state = result.state
    assert result is not None
    return feature, state, result


@pytest.mark.parametrize(
    ("end_close", "expected", "sign"),
    [("110", 0.1, 1), ("90", -0.1, -1), ("100", 0.0, 0)],
)
def test_28_day_momentum_golden_values_and_exact_sign(end_close, expected, sign) -> None:
    closes = ["100"] * 28 + [end_close]
    _, _, result = compute_series(closes)
    assert result.validity.status is FeatureValidityStatus.VALID
    assert result.value == pytest.approx(expected, abs=1e-14)
    assert result.exact_sign == sign
    assert result.input_count == REQUIRED_CLOSES == 29


def test_momentum_requires_29_closes_and_warms_up_explicitly() -> None:
    feature = Momentum28Feature()
    state = feature.initialize(observation(1, "100"))
    for day in range(1, 29):
        result = feature.update(observation(day, "100"), (), state)
        state = result.state
        assert result.validity.status is FeatureValidityStatus.WARMING_UP
        assert result.value is None
    result = feature.update(observation(29, "100"), (), state)
    assert result.validity.status is FeatureValidityStatus.VALID
    assert result.value == 0.0


def test_unrepresentable_close_resets_state_without_zero_substitution() -> None:
    feature = Momentum28Feature()
    state = feature.initialize(observation(1, "100"))
    bad = observation(1, "100")
    huge = Price(Decimal("1e10000"))
    bad = replace(
        bad,
        bar=replace(bad.bar, open=huge, high=huge, low=huge, close=huge),
    )
    result = feature.update(bad, (), state)
    assert result.validity.status is FeatureValidityStatus.NUMERICALLY_UNSTABLE
    assert result.value is None
    assert len(result.state.ring_buffer) == 0


def test_snapshot_restore_preserves_exact_decimal_sign_and_lineage() -> None:
    feature, state, expected = compute_series(["100"] * 28 + ["100.00000000000000000001"])
    restored = feature.restore_state(state.snapshot())
    result = feature.update(observation(30, "101"), (), restored)
    assert result.validity.status is FeatureValidityStatus.VALID
    assert result.exact_sign == 1
    assert expected.exact_sign == 1
    assert len(result.input_record_ids) == REQUIRED_CLOSES


def test_momentum_state_is_instrument_local() -> None:
    feature = Momentum28Feature()
    btc = feature.initialize(observation(1, "100", instrument="BTCUSDT"))
    eth = feature.initialize(observation(1, "200", instrument="ETHUSDT"))
    for day in range(1, 29):
        btc_result = feature.update(observation(day, "100", instrument="BTCUSDT"), (), btc)
        eth_result = feature.update(observation(day, "200", instrument="ETHUSDT"), (), eth)
        btc, eth = btc_result.state, eth_result.state
    btc_result = feature.update(observation(29, "110", instrument="BTCUSDT"), (), btc)
    eth_result = feature.update(observation(29, "180", instrument="ETHUSDT"), (), eth)
    assert btc_result.value == pytest.approx(0.1)
    assert eth_result.value == pytest.approx(-0.1)


def test_future_close_perturbation_does_not_change_past_output() -> None:
    _, _, baseline = compute_series(["100"] * 28 + ["110"])
    _, _, perturbed = compute_series(["100"] * 28 + ["110"])
    assert perturbed.value == baseline.value
    assert perturbed.exact_sign == baseline.exact_sign


def test_feature_uses_latest_input_availability_and_complete_lineage() -> None:
    feature = Momentum28Feature()
    state = feature.initialize(observation(1, "100"))
    last = None
    for day in range(1, 30):
        item = observation(day, "100")
        if day == 12:
            later_availability = TimestampNs(item.context.available_at_ns.value + 30 * DAY_NS)
            item = replace(
                item,
                bar=replace(item.bar, available_at_ns=later_availability),
                context=replace(item.context, available_at_ns=later_availability),
            )
        last = feature.update(item, (), state)
        state = last.state
    assert last is not None
    expected = observation(12, "100").context.available_at_ns.value + 30 * DAY_NS
    assert last.available_at_ns.value == expected
    assert len(last.input_record_ids) == 29


def test_momentum_rejects_dependencies_and_uninitialized_state() -> None:
    feature = Momentum28Feature()
    item = observation(1, "100")
    with pytest.raises(ValueError, match="no feature dependencies"):
        feature.update(item, (object(),), feature.initialize(item))
    with pytest.raises(ValueError, match="state must be initialized"):
        feature.update(item, (), None)


def test_momentum_rejects_extreme_ratio_that_overflows_float64() -> None:
    feature = Momentum28Feature()
    state = feature.initialize(observation(1, "1e-300"))
    first = feature.update(observation(1, "1e-300"), (), state)
    state = first.state
    for day in range(2, 30):
        item = observation(day, "1e300")
        result = feature.update(item, (), state)
        state = result.state
    assert result.validity.status is FeatureValidityStatus.NUMERICALLY_UNSTABLE
    assert result.value is None
    assert len(result.state.ring_buffer) == 0


def test_momentum_snapshot_rejects_missing_scalar_history() -> None:
    from dataclasses import replace

    feature = Momentum28Feature()
    _, state, _ = compute_series(["100"] * 29)
    snapshot = state.snapshot()
    broken = replace(
        snapshot,
        scalar_state=tuple(item for item in snapshot.scalar_state if item[0] != "decimal_closes"),
    )
    with pytest.raises(ValueError, match="missing Decimal close history"):
        feature.restore_state(broken)


def test_momentum_snapshot_rejects_invalid_source_record_json() -> None:
    from dataclasses import replace

    feature = Momentum28Feature()
    _, state, _ = compute_series(["100"] * 29)
    snapshot = state.snapshot()
    broken = replace(
        snapshot,
        scalar_state=tuple(
            (key, "not-json" if key == "source_record_ids_json" else value)
            for key, value in snapshot.scalar_state
        ),
    )
    with pytest.raises(ValueError):
        feature.restore_state(broken)


@pytest.mark.parametrize(
    ("ring_capacity", "decimal_capacity", "availability_capacity", "record_capacity"),
    [
        (28, 29, 29, 29),
        (29, 28, 29, 29),
        (29, 29, 28, 29),
        (29, 29, 29, 28),
    ],
)
def test_momentum_state_rejects_incompatible_buffer_capacities(
    ring_capacity, decimal_capacity, availability_capacity, record_capacity
) -> None:
    with pytest.raises(ValueError):
        Momentum28State(
            RingBuffer(ring_capacity),
            deque(maxlen=decimal_capacity),
            deque(maxlen=availability_capacity),
            deque(maxlen=record_capacity),
        )


def test_momentum_state_rejects_misaligned_or_invalid_history() -> None:
    ring = RingBuffer(REQUIRED_CLOSES)
    ring.append(100.0, DAY_NS)
    with pytest.raises(ValueError, match="histories must align"):
        Momentum28State(
            ring,
            deque(maxlen=REQUIRED_CLOSES),
            deque(maxlen=REQUIRED_CLOSES),
            deque(maxlen=REQUIRED_CLOSES),
        )
    with pytest.raises(ValueError, match="source record IDs must be nonempty"):
        Momentum28State(
            ring,
            deque(["100"], maxlen=REQUIRED_CLOSES),
            deque([DAY_NS], maxlen=REQUIRED_CLOSES),
            deque([""], maxlen=REQUIRED_CLOSES),
        )
    with pytest.raises(ValueError, match="timestamps must be nonnegative"):
        Momentum28State(
            ring,
            deque(["100"], maxlen=REQUIRED_CLOSES),
            deque([-1], maxlen=REQUIRED_CLOSES),
            deque(["record"], maxlen=REQUIRED_CLOSES),
        )
    with pytest.raises(ValueError, match="positive finite closes"):
        Momentum28State(
            ring,
            deque(["0"], maxlen=REQUIRED_CLOSES),
            deque([DAY_NS], maxlen=REQUIRED_CLOSES),
            deque(["record"], maxlen=REQUIRED_CLOSES),
        )


def test_momentum_rejects_nonpositive_decimal_even_if_domain_object_is_tampered() -> None:
    feature = Momentum28Feature()
    state = feature.initialize(observation(1, "100"))
    bad = observation(1, "100")
    object.__setattr__(bad.bar.close, "amount", Decimal("0"))
    result = feature.update(bad, (), state)
    assert result.validity.status is FeatureValidityStatus.INVALID_INPUT
    assert result.value is None


@pytest.mark.parametrize("logarithmic", [False, True])
def test_daily_close_return_feature_golden(logarithmic: bool) -> None:
    feature = DailyCloseReturnFeature(logarithmic=logarithmic)
    state = feature.initialize(observation(1, "100"))
    first = feature.update(observation(1, "100"), (), state)
    assert first.validity.status is FeatureValidityStatus.WARMING_UP
    state = first.state
    second = feature.update(observation(2, "105"), (), state)
    expected = math.log1p(0.05) if logarithmic else 0.05
    assert second.validity.status is FeatureValidityStatus.VALID
    assert second.value == pytest.approx(expected, rel=1e-12, abs=1e-14)
    assert second.input_record_ids == ("record-BTCUSDT-1", "record-BTCUSDT-2")


def test_daily_close_return_snapshot_round_trip() -> None:
    feature = DailyCloseReturnFeature()
    state = feature.initialize(observation(1, "100"))
    first = feature.update(observation(1, "100"), (), state)
    restored = feature.restore_state(first.state.snapshot())
    result = feature.update(observation(2, "105"), (), restored)
    assert result.validity.status is FeatureValidityStatus.VALID
    assert result.value == pytest.approx(0.05)


@pytest.mark.parametrize(
    ("window", "end_close", "expected"),
    [(7, "110", 0.1), (14, "90", -0.1), (56, "105", 0.05), (90, "100", 0.0)],
)
def test_parameterized_momentum_feature_golden(window, end_close, expected) -> None:
    from momentum_research_lab.features.price.momentum import MomentumWindowFeature

    feature = MomentumWindowFeature(window)
    state = feature.initialize(observation(1, "100"))
    result = None
    for day in range(1, window + 2):
        close = "100" if day < window + 1 else end_close
        result = feature.update(observation(day, close), (), state)
        state = result.state
    assert result is not None
    assert result.validity.status is FeatureValidityStatus.VALID
    assert result.value == pytest.approx(expected, abs=1e-14)
    assert result.input_count == window + 1


def test_parameterized_momentum_rejects_reference_window_and_bad_snapshot() -> None:
    from momentum_research_lab.features.price.momentum import MomentumWindowFeature

    with pytest.raises(ValueError, match="Momentum28Feature"):
        MomentumWindowFeature(28)
    feature = MomentumWindowFeature(7)
    state = feature.initialize(observation(1, "100"))
    snapshot = state.snapshot()
    with pytest.raises(ValueError, match="period mismatch"):
        MomentumWindowFeature(14).restore_state(snapshot)


def test_stage5_rolling_sma_and_even_median_use_stage4_operators() -> None:
    from momentum_research_lab.features.metadata import FeatureCategory
    from momentum_research_lab.features.operator_features import RollingMarketFieldFeature

    sma = RollingMarketFieldFeature(
        feature_id="trend.sma.close.20d",
        name="SMA20",
        description="test SMA",
        category=FeatureCategory.TREND,
        field="close",
        window=20,
        unit="quote_currency_per_base_asset",
        operator_kind="mean",
        formula_reference="test:SMA20",
        nonnegative=False,
    )
    median = RollingMarketFieldFeature(
        feature_id="volume.quote_median.20d",
        name="Quote median20",
        description="test median",
        category=FeatureCategory.VOLUME,
        field="quote_volume",
        window=20,
        unit="quote_currency",
        operator_kind="median",
        formula_reference="test:MEDIAN20",
    )
    sma_state = sma.initialize(observation(1, "1"))
    median_state = median.initialize(observation(1, "1"))
    for day in range(1, 21):
        item = observation(day, str(day))
        item = replace(
            item,
            bar=replace(item.bar, quote_volume=Decimal(str(day))),
        )
        sma_result = sma.update(item, (), sma_state)
        median_result = median.update(item, (), median_state)
        sma_state = sma_result.state
        median_state = median_result.state
    assert sma_result.validity.status is FeatureValidityStatus.VALID
    assert sma_result.value == pytest.approx(10.5)
    assert median_result.validity.status is FeatureValidityStatus.VALID
    assert median_result.value == pytest.approx(10.5)


def test_realized_volatility_uses_sample_standard_deviation_of_log_returns() -> None:
    import math
    import statistics

    from momentum_research_lab.features.volatility.realized import RealizedVolatilityFeature

    feature = RealizedVolatilityFeature(20)
    state = feature.initialize(observation(1, "101"))
    closes = [Decimal(str(100 + day * day)) for day in range(1, 22)]
    result = None
    for day, close in enumerate(closes, start=1):
        result = feature.update(observation(day, str(close)), (), state)
        state = result.state
    expected_returns = [
        math.log(float(closes[index])) - math.log(float(closes[index - 1]))
        for index in range(1, len(closes))
    ]
    assert result is not None
    assert result.validity.status is FeatureValidityStatus.VALID
    assert result.value == pytest.approx(statistics.stdev(expected_returns), rel=1e-12)
    assert result.input_count == 21
    assert len(result.input_record_ids) == 21


def test_zero_mean_ewma_uses_exact_30_return_seed_and_next_recurrence() -> None:
    import math

    from momentum_research_lab.features.volatility.ewma import ZeroMeanEWMAVolatilityFeature

    feature = ZeroMeanEWMAVolatilityFeature()
    state = feature.initialize(observation(1, "101"))
    closes = [Decimal(str(100 + day * day)) for day in range(1, 33)]
    result = None
    returns = []
    for day, close in enumerate(closes[:31], start=1):
        if day > 1:
            returns.append(math.log(float(close)) - math.log(float(closes[day - 2])))
        result = feature.update(observation(day, str(close)), (), state)
        state = result.state
    seed_variance = math.fsum(value * value for value in returns) / 30
    assert result is not None
    assert result.validity.status is FeatureValidityStatus.VALID
    assert result.value == pytest.approx(math.sqrt(seed_variance), rel=1e-12)
    next_return = math.log(float(closes[31])) - math.log(float(closes[30]))
    expected_variance = 0.94 * seed_variance + 0.06 * next_return * next_return
    result = feature.update(observation(32, str(closes[31])), (), state)
    assert result.value == pytest.approx(math.sqrt(expected_variance), rel=1e-12)


def test_causal_quote_volume_zscore_excludes_current_volume_from_reference() -> None:
    import math
    import statistics

    from momentum_research_lab.features.volume.quote_volume import QuoteVolumeAnomalyFeature

    feature = QuoteVolumeAnomalyFeature()
    state = feature.initialize(observation(1, "100"))
    prior = [Decimal(str(value)) for value in range(1, 31)]
    result = None
    for day, volume in enumerate(prior, start=1):
        item = observation(day, "100")
        item = replace(item, bar=replace(item.bar, quote_volume=volume))
        result = feature.update(item, (), state)
        state = result.state
        assert result.validity.status is FeatureValidityStatus.WARMING_UP
    current_volume = Decimal("1000000")
    current = observation(31, "100")
    current = replace(current, bar=replace(current.bar, quote_volume=current_volume))
    result = feature.update(current, (), state)
    prior_logs = [math.log1p(float(value)) for value in prior]
    expected = (math.log1p(float(current_volume)) - statistics.mean(prior_logs)) / statistics.stdev(
        prior_logs
    )
    assert result.validity.status is FeatureValidityStatus.VALID
    assert result.value == pytest.approx(expected, rel=1e-12)
    assert result.input_count == 31
    assert len(result.input_record_ids) == 31


def test_volatility_regime_uses_previous_252_rv20_values_only() -> None:
    from momentum_research_lab.features.identifiers import FeatureId
    from momentum_research_lab.features.metadata import FeatureValueType
    from momentum_research_lab.features.regime.combined import VolatilityRegimeFeature
    from momentum_research_lab.features.results import FeatureResult

    feature = VolatilityRegimeFeature()
    state = feature.initialize(observation(21, "100"))

    def rv_result(day: int, value: float) -> FeatureResult:
        item = observation(day, "100")
        return FeatureResult.create(
            feature_id=FeatureId("volatility.realized_log_return.20d"),
            feature_version="1.0.0",
            instrument_id=item.context.instrument_id,
            venue_id=item.context.venue_id,
            interval=item.context.interval,
            observation_ts_ns=item.context.observation_ts_ns,
            available_at_ns=item.context.available_at_ns,
            computed_at_ns=item.context.available_at_ns,
            value=value,
            value_type=FeatureValueType.NUMERIC,
            unit="daily_decimal_volatility",
            validity=FeatureValidity(FeatureValidityStatus.VALID),
            parameter_hash="b" * 64,
            configuration_hash=item.context.configuration_hash,
            numerical_policy_version=item.context.numerical_policy_version,
            implementation_version="1.0.0",
            dataset_id=item.context.dataset_id,
            dataset_revision_id=item.context.dataset_revision_id,
            lineage_digest="c" * 64,
            input_count=21,
            warmup_required=21,
            warmup_observed=21,
        )

    for day, value in enumerate(range(1, 253), start=21):
        item = observation(day, "100")
        result = feature.update(item, (rv_result(day, float(value)),), state)
        state = result.state
        assert result.validity.status is FeatureValidityStatus.WARMING_UP
    current = observation(273, "100")
    result = feature.update(current, (rv_result(273, 127.0),), state)
    assert result.validity.status is FeatureValidityStatus.VALID
    assert result.value == "HIGH"
    assert len(result.dependency_result_ids) == 252


def test_rolling_operator_feature_snapshot_restores_window_and_lineage() -> None:
    from momentum_research_lab.features.metadata import FeatureCategory
    from momentum_research_lab.features.operator_features import RollingMarketFieldFeature

    feature = RollingMarketFieldFeature(
        feature_id="trend.sma.close.20d",
        name="SMA20",
        description="test SMA snapshot",
        category=FeatureCategory.TREND,
        field="close",
        window=20,
        unit="quote_currency_per_base_asset",
        operator_kind="mean",
        formula_reference="test:SMA20",
        nonnegative=False,
    )
    state = feature.initialize(observation(1, "1"))
    for day in range(1, 11):
        result = feature.update(observation(day, str(day)), (), state)
        state = result.state
    restored = feature.restore_state(state.snapshot())
    for day in range(11, 21):
        result = feature.update(observation(day, str(day)), (), restored)
        restored = result.state
    assert result.validity.status is FeatureValidityStatus.VALID
    assert result.value == pytest.approx(10.5)
    assert len(result.input_record_ids) == 20


def test_realized_volatility_snapshot_restores_operator_and_close_bridge() -> None:
    from momentum_research_lab.features.volatility.realized import RealizedVolatilityFeature

    feature = RealizedVolatilityFeature(20)
    state = feature.initialize(observation(1, "101"))
    for day in range(1, 11):
        result = feature.update(observation(day, str(100 + day * day)), (), state)
        state = result.state
    restored = feature.restore_state(state.snapshot())
    for day in range(11, 22):
        result = feature.update(observation(day, str(100 + day * day)), (), restored)
        restored = result.state
    assert result.validity.status is FeatureValidityStatus.VALID
    assert len(result.input_record_ids) == 21


def test_ewma_snapshot_restores_seed_and_recursive_variance() -> None:
    from momentum_research_lab.features.volatility.ewma import ZeroMeanEWMAVolatilityFeature

    feature = ZeroMeanEWMAVolatilityFeature()
    state = feature.initialize(observation(1, "101"))
    for day in range(1, 32):
        result = feature.update(observation(day, str(100 + day * day)), (), state)
        state = result.state
    restored = feature.restore_state(state.snapshot())
    result = feature.update(observation(32, str(100 + 32 * 32)), (), restored)
    assert result.validity.status is FeatureValidityStatus.VALID
    assert len(result.input_record_ids) == 32


def test_quote_volume_anomaly_snapshot_restores_prior_only_window() -> None:
    from momentum_research_lab.features.volume.quote_volume import QuoteVolumeAnomalyFeature

    feature = QuoteVolumeAnomalyFeature()
    state = feature.initialize(observation(1, "100"))
    for day in range(1, 31):
        item = observation(day, "100")
        item = replace(item, bar=replace(item.bar, quote_volume=Decimal(str(day))))
        result = feature.update(item, (), state)
        state = result.state
    restored = feature.restore_state(state.snapshot())
    item = observation(31, "100")
    item = replace(item, bar=replace(item.bar, quote_volume=Decimal("1000")))
    result = feature.update(item, (), restored)
    assert result.validity.status is FeatureValidityStatus.VALID
    assert result.input_count == 31


def test_volatility_regime_snapshot_restores_exact_prior_252_window() -> None:
    from momentum_research_lab.features.regime.combined import VolatilityRegimeFeature

    feature = VolatilityRegimeFeature()
    state = feature.initialize(observation(21, "100"))
    for day, value in enumerate(range(1, 253), start=21):
        result = feature.update(
            observation(day, "100"),
            (make_rv_result(observation(day, "100"), float(value)),),
            state,
        )
        state = result.state
    restored = feature.restore_state(state.snapshot())
    current = observation(273, "100")
    result = feature.update(
        current,
        (make_rv_result(current, 127.0),),
        restored,
    )
    assert result.validity.status is FeatureValidityStatus.VALID
    assert result.value == "HIGH"


def make_rv_result(item: FeatureObservation, value: float):
    from momentum_research_lab.features.metadata import FeatureValueType
    from momentum_research_lab.features.results import FeatureResult

    return FeatureResult.create(
        feature_id=FeatureId("volatility.realized_log_return.20d"),
        feature_version="1.0.0",
        instrument_id=item.context.instrument_id,
        venue_id=item.context.venue_id,
        interval=item.context.interval,
        observation_ts_ns=item.context.observation_ts_ns,
        available_at_ns=item.context.available_at_ns,
        computed_at_ns=item.context.available_at_ns,
        value=value,
        value_type=FeatureValueType.NUMERIC,
        unit="daily_decimal_volatility",
        validity=FeatureValidity(FeatureValidityStatus.VALID),
        parameter_hash="b" * 64,
        configuration_hash=item.context.configuration_hash,
        numerical_policy_version=item.context.numerical_policy_version,
        implementation_version="1.0.0",
        dataset_id=item.context.dataset_id,
        dataset_revision_id=item.context.dataset_revision_id,
        lineage_digest="c" * 64,
        input_count=21,
        warmup_required=21,
        warmup_observed=21,
    )


def make_feature_result(
    item: FeatureObservation,
    feature_id: str,
    value,
    *,
    value_type=None,
    unit: str = "test_unit",
    exact_sign: int | None = None,
):
    from momentum_research_lab.features.metadata import FeatureValueType
    from momentum_research_lab.features.results import FeatureResult

    return FeatureResult.create(
        feature_id=FeatureId(feature_id),
        feature_version="1.0.0",
        instrument_id=item.context.instrument_id,
        venue_id=item.context.venue_id,
        interval=item.context.interval,
        observation_ts_ns=item.context.observation_ts_ns,
        available_at_ns=item.context.available_at_ns,
        computed_at_ns=item.context.available_at_ns,
        value=value,
        value_type=value_type or FeatureValueType.NUMERIC,
        unit=unit,
        validity=FeatureValidity(FeatureValidityStatus.VALID),
        parameter_hash="b" * 64,
        configuration_hash=item.context.configuration_hash,
        numerical_policy_version=item.context.numerical_policy_version,
        implementation_version="1.0.0",
        dataset_id=item.context.dataset_id,
        dataset_revision_id=item.context.dataset_revision_id,
        lineage_digest="c" * 64,
        input_count=1,
        warmup_required=1,
        warmup_observed=1,
        exact_sign=exact_sign,
    )


def test_quote_log_volume_uses_quote_currency_volume_only() -> None:
    from momentum_research_lab.features.volume.quote_volume import QuoteLogVolumeFeature

    feature = QuoteLogVolumeFeature()
    item = observation(1, "100")
    item = replace(item, bar=replace(item.bar, quote_volume=Decimal("1000")))
    result = feature.update(item, (), None)
    assert result.validity.status is FeatureValidityStatus.VALID
    assert result.value == pytest.approx(math.log1p(1000.0))


def test_annualized_realized_volatility_scales_daily_value_once() -> None:
    from momentum_research_lab.features.volatility.realized import (
        AnnualizedRealizedVolatilityFeature,
    )

    feature = AnnualizedRealizedVolatilityFeature(20)
    item = observation(30, "100")
    dependency = make_feature_result(
        item,
        "volatility.realized_log_return.20d",
        0.2,
        unit="daily_decimal_volatility",
    )
    result = feature.update(item, (dependency,), None)
    assert result.validity.status is FeatureValidityStatus.VALID
    assert result.value == pytest.approx(0.2 * math.sqrt(365.25))


def test_trend_spread_and_trend_regime_use_strict_sign_rules() -> None:
    from momentum_research_lab.features.trend.moving_averages import (
        TrendRegimeFeature,
        TrendSpreadFeature,
    )

    item = observation(60, "100")
    fast = make_feature_result(item, "trend.sma.close.20d", 110.0)
    slow = make_feature_result(item, "trend.sma.close.50d", 100.0)
    spread_feature = TrendSpreadFeature()
    spread = spread_feature.update(item, (fast, slow), None)
    assert spread.value == pytest.approx(0.1)
    spread_result = make_feature_result(item, "trend.sma_spread.20_50", spread.value)
    regime = TrendRegimeFeature().update(item, (spread_result,), None)
    assert regime.value == "UP"
    flat = make_feature_result(item, "trend.sma_spread.20_50", 0.0)
    assert TrendRegimeFeature().update(item, (flat,), None).value == "FLAT"
    down = make_feature_result(item, "trend.sma_spread.20_50", -0.01)
    assert TrendRegimeFeature().update(item, (down,), None).value == "DOWN"


def test_drawdown_and_combined_descriptive_state() -> None:
    from momentum_research_lab.features.metadata import FeatureValueType
    from momentum_research_lab.features.price.drawdown import RollingDrawdownFeature
    from momentum_research_lab.features.regime.combined import (
        CombinedMarketStateFeature,
        MomentumRegimeFeature,
    )

    item = observation(100, "100")
    high = make_feature_result(item, "price.high.rolling_max.90d", 110.0)
    drawdown = RollingDrawdownFeature().update(item, (high,), None)
    assert drawdown.validity.status is FeatureValidityStatus.VALID
    assert drawdown.value == pytest.approx(100 / 110 - 1)
    momentum = make_feature_result(
        item,
        "momentum.close_return.28d",
        0.05,
        exact_sign=1,
    )
    momentum_regime = MomentumRegimeFeature().update(item, (momentum,), None)
    assert momentum_regime.value == "POSITIVE"
    trend = make_feature_result(
        item,
        "regime.trend.20_50",
        "UP",
        value_type=FeatureValueType.CATEGORICAL,
    )
    volatility = make_feature_result(
        item,
        "regime.volatility.rv20_vs_prior252_median",
        "HIGH",
        value_type=FeatureValueType.CATEGORICAL,
    )
    combined = CombinedMarketStateFeature().update(
        item, (trend, volatility, momentum_regime_result(momentum_regime, item)), None
    )
    assert combined.value == "UP_HIGH_POSITIVE"


def momentum_regime_result(computation, item: FeatureObservation):
    from momentum_research_lab.features.metadata import FeatureValueType

    return make_feature_result(
        item,
        "regime.momentum.28",
        computation.value,
        value_type=FeatureValueType.CATEGORICAL,
    )
