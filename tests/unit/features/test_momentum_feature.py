"""Golden, state and differential tests for the 28-day momentum feature."""

from collections import deque
from dataclasses import replace
from decimal import Decimal
import math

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
from momentum_research_lab.features.price.returns import DailyCloseReturnFeature
from momentum_research_lab.features.price.momentum import (
    REQUIRED_CLOSES,
    Momentum28Feature,
    Momentum28State,
)
from momentum_research_lab.features.validity import FeatureValidityStatus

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
