"""Unit and property tests for deterministic stateful numerical operators."""

from __future__ import annotations

import json
import math

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from momentum_research_lab.computation import (
    EmaSeedPolicy,
    EWMACovariance,
    EWMAMeanTreatment,
    EWMAVariance,
    ExponentialMovingAverage,
    InvalidInputPolicy,
    OperatorRegistry,
    OperatorSnapshot,
    OperatorStatus,
    RingBuffer,
    RingBufferSnapshot,
    RollingCovariance,
    RollingMean,
    RollingMinMax,
    RollingQuantile,
    RollingVariance,
    WelfordAccumulator,
    build_default_operator_registry,
)


def test_ring_buffer_empty_append_wraparound_and_readonly_copy() -> None:
    buffer = RingBuffer(3)
    assert len(buffer) == 0
    assert buffer.to_tuple() == ()
    assert buffer.oldest is None
    assert buffer.values().dtype == np.float64
    assert buffer.append(1.0, 1) is None
    assert buffer.append(2.0, 2) is None
    assert buffer.append(3.0, 3) is None
    assert buffer.to_tuple() == (1.0, 2.0, 3.0)
    assert buffer.append(4.0, 4) == 1.0
    assert buffer.to_tuple() == (2.0, 3.0, 4.0)
    assert buffer.timestamps() == (2, 3, 4)
    values = buffer.values()
    assert values.tolist() == [2.0, 3.0, 4.0]
    with pytest.raises(ValueError):
        values[0] = 99.0
    assert buffer.to_tuple() == (2.0, 3.0, 4.0)


@pytest.mark.parametrize("capacity", [0, -1, True, 1.5])
def test_ring_buffer_rejects_invalid_capacity(capacity) -> None:
    with pytest.raises(ValueError):
        RingBuffer(capacity)


@pytest.mark.parametrize(
    "value,timestamp",
    [(math.nan, None), (math.inf, None), (True, None), (1.0, -1), (1.0, True)],
)
def test_ring_buffer_rejects_invalid_values_and_timestamps(value, timestamp) -> None:
    buffer = RingBuffer(2)
    with pytest.raises(ValueError):
        buffer.append(value, timestamp)


def test_ring_buffer_snapshot_round_trip_and_schema_validation() -> None:
    buffer = RingBuffer(2)
    buffer.append(1.25, 5)
    buffer.append(-2.5, None)
    snapshot = buffer.snapshot()
    restored = RingBuffer.from_snapshot(snapshot)
    assert restored.capacity == 2
    assert restored.to_tuple() == buffer.to_tuple()
    assert restored.timestamps() == buffer.timestamps()
    with pytest.raises(ValueError):
        RingBuffer.from_snapshot(RingBufferSnapshot(2, 2, (1.0,), (None,)))
    with pytest.raises(ValueError):
        RingBuffer.from_snapshot(RingBufferSnapshot(1, 1, (1.0, 2.0), (None, None)))


@given(
    values=st.lists(
        st.floats(
            min_value=-1e6,
            max_value=1e6,
            allow_nan=False,
            allow_infinity=False,
        ),
        max_size=100,
    ),
    capacity=st.integers(min_value=1, max_value=20),
)
@settings(max_examples=80, deadline=None)
def test_ring_buffer_property_matches_recent_suffix(values: list[float], capacity: int) -> None:
    buffer = RingBuffer(capacity)
    for value in values:
        buffer.append(value)
    assert buffer.to_tuple() == tuple(values[-capacity:])


def test_welford_population_and_sample_statistics() -> None:
    operator = WelfordAccumulator()
    assert operator.current().status is OperatorStatus.EMPTY
    assert operator.sample_variance is None
    assert operator.update(2.0).value == 2.0
    assert operator.population_variance == 0.0
    assert operator.sample_variance is None
    operator.update(4.0)
    operator.update(6.0)
    assert operator.mean == pytest.approx(4.0)
    assert operator.population_variance == pytest.approx(8.0 / 3.0)
    assert operator.sample_variance == pytest.approx(4.0)
    with pytest.raises(ValueError):
        operator.variance(2)


def test_welford_large_offset_constant_series_and_reset() -> None:
    operator = WelfordAccumulator()
    for value in (1e12 + 1, 1e12 + 2, 1e12 + 3):
        operator.update(value)
    assert operator.mean == pytest.approx(1e12 + 2)
    assert operator.sample_variance == pytest.approx(1.0)
    operator.reset()
    for _ in range(8):
        operator.update(7.0)
    assert operator.population_variance == 0.0
    assert operator.accepted_count == 8


def test_invalid_input_policies_do_not_silently_substitute_zero() -> None:
    rejecting = RollingMean(2)
    rejecting.update(2.0, 10)
    with pytest.raises(ValueError):
        rejecting.update(math.nan, 11)
    assert rejecting.accepted_count == 1
    assert rejecting.last_timestamp_ns == 10

    skipping = RollingMean(2, InvalidInputPolicy.SKIP_INVALID)
    skipping.update(2.0, 10)
    result = skipping.update(None, 11)
    assert result.status is OperatorStatus.INVALID_INPUT
    assert skipping.accepted_count == 1
    assert skipping.last_timestamp_ns == 11
    assert skipping.update(4.0, 12).status is OperatorStatus.VALID
    assert skipping.current().value == pytest.approx(3.0)

    resetting = RollingMean(2, InvalidInputPolicy.RESET_ON_GAP)
    resetting.update(2.0, 10)
    result = resetting.update(math.inf, 11)
    assert result.status is OperatorStatus.INVALID_INPUT
    assert resetting.accepted_count == 0
    assert resetting.last_timestamp_ns == 11
    assert resetting.current().status is OperatorStatus.EMPTY


def test_operator_timestamps_must_be_monotonic_and_equal_times_are_allowed() -> None:
    operator = WelfordAccumulator()
    operator.update(1.0, 10)
    operator.update(2.0, 10)
    with pytest.raises(ValueError):
        operator.update(3.0, 9)
    assert operator.accepted_count == 2


def test_rolling_mean_warmup_expiration_and_compensated_rebase() -> None:
    operator = RollingMean(3)
    assert operator.current().status is OperatorStatus.EMPTY
    assert operator.update(1.0).status is OperatorStatus.WARMING_UP
    operator.update(2.0)
    assert operator.update(3.0).value == pytest.approx(2.0)
    assert operator.update(4.0).value == pytest.approx(3.0)
    for value in range(5, 301):
        operator.update(float(value))
    assert operator.current().value == pytest.approx(math.fsum((298.0, 299.0, 300.0)) / 3)


def test_rolling_variance_population_sample_and_stability() -> None:
    population = RollingVariance(3, ddof=0)
    sample = RollingVariance(3, ddof=1)
    for value in (1.0, 2.0, 3.0):
        population.update(value)
        sample.update(value)
    assert population.current().value == pytest.approx(2.0 / 3.0)
    assert sample.current().value == pytest.approx(1.0)
    assert sample.standard_deviation == pytest.approx(1.0)
    for value in (4.0, 5.0):
        population.update(value)
        sample.update(value)
    assert population.current().value == pytest.approx(2.0 / 3.0)
    assert sample.current().value == pytest.approx(1.0)


def test_rolling_variance_large_offset_rebase_and_constant_series() -> None:
    operator = RollingVariance(5, ddof=0)
    for index in range(600):
        operator.update(1e12 + float(index % 7))
    values = [1e12 + float(index % 7) for index in range(595, 600)]
    mean = math.fsum(values) / len(values)
    expected = math.fsum((value - mean) ** 2 for value in values) / len(values)
    assert operator.current().value == pytest.approx(expected, rel=1e-10, abs=1e-12)
    constant = RollingVariance(2)
    constant.update(3.0)
    constant.update(3.0)
    assert constant.current().value == 0.0


@pytest.mark.parametrize("window,ddof", [(0, 0), (-1, 0), (1, 1), (True, 0), (3, 2)])
def test_rolling_variance_rejects_invalid_parameters(window, ddof) -> None:
    with pytest.raises(ValueError):
        RollingVariance(window, ddof)


def test_rolling_covariance_pair_alignment_and_sample_population() -> None:
    sample = RollingCovariance(3, ddof=1)
    population = RollingCovariance(3, ddof=0)
    pairs = ((1.0, 2.0), (2.0, 4.0), (3.0, 6.0))
    for x, y in pairs:
        sample.update(x, y)
        population.update(x, y)
    assert sample.current().value == pytest.approx(2.0)
    assert population.current().value == pytest.approx(4.0 / 3.0)
    sample.update(4.0, 8.0)
    assert sample.current().value == pytest.approx(2.0)


def test_rolling_covariance_rebase_and_invalid_pair_is_atomic() -> None:
    operator = RollingCovariance(4, invalid_policy=InvalidInputPolicy.SKIP_INVALID)
    for index in range(300):
        operator.update(float(index), float(index * 3))
    previous = operator.current().value
    result = operator.update(301.0, math.nan)
    assert result.status is OperatorStatus.INVALID_INPUT
    assert operator.accepted_count == 300
    assert operator.current().value == previous
    assert operator.current().value == pytest.approx(5.0)


def test_rolling_covariance_rejects_bad_parameters() -> None:
    with pytest.raises(ValueError):
        RollingCovariance(1, ddof=1)
    with pytest.raises(ValueError):
        RollingCovariance(4, ddof=2)


def test_ema_first_valid_seed_and_span_convention() -> None:
    operator = ExponentialMovingAverage(0.5)
    assert operator.current().status is OperatorStatus.EMPTY
    assert operator.update(10.0).value == 10.0
    assert operator.update(14.0).value == 12.0
    from_span = ExponentialMovingAverage.from_span(3)
    assert from_span.alpha == pytest.approx(0.5)
    assert from_span.update(10.0).value == 10.0


def test_ema_initial_sma_seed_and_invalid_policy() -> None:
    operator = ExponentialMovingAverage(0.5, EmaSeedPolicy.INITIAL_SMA, seed_period=3)
    assert operator.update(1.0).status is OperatorStatus.WARMING_UP
    assert operator.update(2.0).status is OperatorStatus.WARMING_UP
    assert operator.update(3.0).value == pytest.approx(2.0)
    assert operator.update(4.0).value == pytest.approx(3.0)
    with pytest.raises(ValueError):
        ExponentialMovingAverage(0.5, EmaSeedPolicy.INITIAL_SMA)
    with pytest.raises(ValueError):
        ExponentialMovingAverage(0.0)
    with pytest.raises(ValueError):
        ExponentialMovingAverage.from_span(0)


def test_ewma_variance_zero_mean_and_recursive_mean_conventions() -> None:
    zero_mean = EWMAVariance(0.5)
    assert zero_mean.update(2.0).value == pytest.approx(4.0)
    assert zero_mean.update(4.0).value == pytest.approx(10.0)
    recursive = EWMAVariance(0.5, EWMAMeanTreatment.RECURSIVE_MEAN)
    assert recursive.update(2.0).value == 0.0
    assert recursive.update(4.0).value == pytest.approx(2.0)
    assert recursive.mean == pytest.approx(3.0)


def test_ewma_covariance_zero_mean_and_recursive_mean_conventions() -> None:
    zero_mean = EWMACovariance(0.5)
    assert zero_mean.update(2.0, 3.0).value == pytest.approx(6.0)
    assert zero_mean.update(4.0, 5.0).value == pytest.approx(13.0)
    recursive = EWMACovariance(0.5, EWMAMeanTreatment.RECURSIVE_MEAN)
    assert recursive.update(2.0, 3.0).value == 0.0
    assert recursive.update(4.0, 5.0).value == pytest.approx(2.0)


@pytest.mark.parametrize("decay", [-0.1, 1.0, math.nan, True])
def test_ewma_rejects_invalid_decay(decay) -> None:
    with pytest.raises(ValueError):
        EWMAVariance(decay)
    with pytest.raises(ValueError):
        EWMACovariance(decay)


def test_rolling_minmax_warmup_duplicates_and_expiration() -> None:
    operator = RollingMinMax(3)
    assert operator.current().status is OperatorStatus.EMPTY
    operator.update(2.0)
    operator.update(2.0)
    assert operator.update(2.0).value == (2.0, 2.0)
    operator.update(1.0)
    assert operator.current().value == (1.0, 2.0)
    operator.update(0.0)
    assert operator.current().value == (0.0, 2.0)
    operator.update(3.0)
    assert operator.current().value == (0.0, 3.0)
    assert operator._minimum[0][0] == 4


def test_rolling_minmax_monotonic_series_and_parameter_validation() -> None:
    increasing = RollingMinMax(4)
    decreasing = RollingMinMax(4)
    for value in range(10):
        increasing.update(value)
        decreasing.update(-value)
    assert increasing.current().value == (6.0, 9.0)
    assert decreasing.current().value == (-9.0, -6.0)
    with pytest.raises(ValueError):
        RollingMinMax(0)


def test_rolling_quantile_linear_interpolation_and_window_expiration() -> None:
    median = RollingQuantile(4, 0.5)
    for value in (1.0, 4.0, 2.0, 3.0):
        result = median.update(value)
    assert result.value == pytest.approx(2.5)
    assert median.update(10.0).value == pytest.approx(3.5)
    minimum = RollingQuantile(2, 0.0)
    maximum = RollingQuantile(2, 1.0)
    for value in (5.0, 1.0, 3.0):
        minimum.update(value)
        maximum.update(value)
    assert minimum.current().value == 1.0
    assert maximum.current().value == 3.0


@pytest.mark.parametrize("quantile", [-0.1, 1.1, math.nan, True])
def test_rolling_quantile_rejects_invalid_quantile(quantile) -> None:
    with pytest.raises(ValueError):
        RollingQuantile(3, quantile)


def test_operator_snapshot_hashes_and_json_validation() -> None:
    operator = RollingMean(2)
    operator.update(1.0)
    snapshot = operator.snapshot()
    restored = OperatorSnapshot.from_bytes(snapshot.to_bytes())
    assert restored == snapshot
    value = json.loads(snapshot.to_bytes())
    value["state"]["sum"] = 999.0
    with pytest.raises(ValueError):
        OperatorSnapshot.from_bytes(json.dumps(value).encode())
    with pytest.raises(ValueError):
        OperatorSnapshot.from_bytes(b"{")
    with pytest.raises(ValueError):
        OperatorSnapshot.from_bytes(b"[]")


def test_default_registry_restores_all_operator_types_and_rejects_unknown() -> None:
    registry = build_default_operator_registry()
    operators = [
        WelfordAccumulator(),
        RollingMean(3),
        RollingVariance(3),
        RollingCovariance(3),
        ExponentialMovingAverage(0.3),
        EWMAVariance(0.9),
        EWMACovariance(0.9),
        RollingMinMax(3),
        RollingQuantile(3, 0.5),
    ]
    assert len(registry.registered_types) == len(operators)
    for operator in operators:
        restored = registry.restore(operator.snapshot().to_bytes())
        assert type(restored) is type(operator)
        assert restored.snapshot() == operator.snapshot()
    with pytest.raises(ValueError):
        registry.restore(OperatorSnapshot.create("unknown", "1", {}, {}))


def test_registry_rejects_duplicate_and_empty_registration() -> None:
    registry = OperatorRegistry()
    registry.register("mean", RollingMean.from_snapshot)
    with pytest.raises(ValueError):
        registry.register("mean", RollingMean.from_snapshot)
    with pytest.raises(ValueError):
        registry.register("", RollingMean.from_snapshot)


def test_operator_snapshot_restore_continuation_matches_uninterrupted_state() -> None:
    registry = build_default_operator_registry()
    pairs = [(float(i), float(i * 2 + 1)) for i in range(20)]
    cases = [
        (RollingMean(5), lambda op, pair: op.update(pair[0])),
        (RollingVariance(5), lambda op, pair: op.update(pair[0])),
        (RollingCovariance(5), lambda op, pair: op.update(*pair)),
        (ExponentialMovingAverage(0.25), lambda op, pair: op.update(pair[0])),
        (EWMAVariance(0.9), lambda op, pair: op.update(pair[0])),
        (EWMACovariance(0.9), lambda op, pair: op.update(*pair)),
        (RollingMinMax(5), lambda op, pair: op.update(pair[0])),
        (RollingQuantile(5, 0.75), lambda op, pair: op.update(pair[0])),
        (WelfordAccumulator(), lambda op, pair: op.update(pair[0])),
    ]
    for operator, update in cases:
        for pair in pairs[:11]:
            update(operator, pair)
        restored = registry.restore(operator.snapshot())
        for pair in pairs[11:]:
            update(operator, pair)
            update(restored, pair)
        assert restored.snapshot() == operator.snapshot()


@given(
    values=st.lists(
        st.floats(
            min_value=-1e5,
            max_value=1e5,
            allow_nan=False,
            allow_infinity=False,
        ),
        min_size=1,
        max_size=80,
    ),
    window=st.integers(min_value=1, max_value=20),
)
@settings(max_examples=60, deadline=None, derandomize=True)
def test_rolling_mean_property_matches_independent_window_reference(
    values: list[float], window: int
) -> None:
    operator = RollingMean(window)
    for index, value in enumerate(values):
        result = operator.update(value)
        current = values[max(0, index - window + 1) : index + 1]
        if len(current) < window:
            assert result.status is OperatorStatus.WARMING_UP
        else:
            assert result.value == pytest.approx(math.fsum(current) / window, rel=1e-11, abs=1e-10)


@given(
    values=st.lists(
        st.floats(
            min_value=-1e4,
            max_value=1e4,
            allow_nan=False,
            allow_infinity=False,
        ),
        min_size=1,
        max_size=80,
    ),
    window=st.integers(min_value=2, max_value=15),
)
@settings(max_examples=60, deadline=None, derandomize=True)
def test_rolling_variance_property_matches_independent_reference(
    values: list[float], window: int
) -> None:
    operator = RollingVariance(window, ddof=1)
    for index, value in enumerate(values):
        result = operator.update(value)
        current = values[max(0, index - window + 1) : index + 1]
        if len(current) < window:
            assert result.status is OperatorStatus.WARMING_UP
        else:
            mean = math.fsum(current) / window
            expected = math.fsum((item - mean) ** 2 for item in current) / (window - 1)
            assert result.value == pytest.approx(expected, rel=1e-9, abs=1e-10)


@given(
    values=st.lists(
        st.floats(
            min_value=-100,
            max_value=100,
            allow_nan=False,
            allow_infinity=False,
        ),
        min_size=1,
        max_size=80,
    ),
    window=st.integers(min_value=1, max_value=15),
)
@settings(max_examples=60, deadline=None, derandomize=True)
def test_rolling_minmax_property_matches_independent_reference(
    values: list[float], window: int
) -> None:
    operator = RollingMinMax(window)
    for index, value in enumerate(values):
        result = operator.update(value)
        current = values[max(0, index - window + 1) : index + 1]
        if len(current) < window:
            assert result.status is OperatorStatus.WARMING_UP
        else:
            assert result.value == (min(current), max(current))


@given(
    values=st.lists(
        st.floats(
            min_value=-100,
            max_value=100,
            allow_nan=False,
            allow_infinity=False,
        ),
        min_size=1,
        max_size=80,
    ),
    window=st.integers(min_value=1, max_value=15),
    quantile=st.floats(min_value=0, max_value=1, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=60, deadline=None)
def test_rolling_quantile_property_matches_sorted_reference(
    values: list[float], window: int, quantile: float
) -> None:
    operator = RollingQuantile(window, quantile)
    for index, value in enumerate(values):
        result = operator.update(value)
        current = sorted(values[max(0, index - window + 1) : index + 1])
        if len(current) < window:
            assert result.status is OperatorStatus.WARMING_UP
        else:
            position = (window - 1) * quantile
            lower, upper = math.floor(position), math.ceil(position)
            fraction = position - lower
            expected = current[lower] * (1.0 - fraction) + current[upper] * fraction
            assert result.value == pytest.approx(expected, rel=1e-12, abs=1e-12)


def _resigned_snapshot(snapshot: OperatorSnapshot, state: dict) -> OperatorSnapshot:
    return OperatorSnapshot.create(
        snapshot.operator_type,
        snapshot.operator_version,
        dict(snapshot.parameters),
        state,
    )


def test_timestamp_normalization_and_base_restore_rejections() -> None:
    from momentum_research_lab.computation.base import normalize_timestamp
    from momentum_research_lab.domain.primitives import TimestampNs

    assert normalize_timestamp(TimestampNs(12)) == 12
    assert normalize_timestamp(None) is None
    for timestamp in (-1, True, 1.5):
        with pytest.raises(ValueError):
            normalize_timestamp(timestamp)
    operator = RollingMean(2)
    snapshot = operator.snapshot()
    for field, value in (
        ("accepted_count", -1),
        ("accepted_count", True),
        ("invalid_input_count", -1),
        ("invalid_input_count", False),
    ):
        state = dict(snapshot.state)
        state[field] = value
        with pytest.raises(ValueError):
            RollingMean.from_snapshot(_resigned_snapshot(snapshot, state))
    state = dict(snapshot.state)
    state["last_timestamp_ns"] = -1
    with pytest.raises(ValueError):
        RollingMean.from_snapshot(_resigned_snapshot(snapshot, state))


def test_base_snapshot_type_and_version_mismatch() -> None:
    snapshot = RollingMean(2).snapshot()
    wrong_type = OperatorSnapshot.create(
        "other", snapshot.operator_version, snapshot.parameters, snapshot.state
    )
    wrong_version = OperatorSnapshot.create(
        snapshot.operator_type, "99.0.0", snapshot.parameters, snapshot.state
    )
    with pytest.raises(ValueError):
        RollingMean.from_snapshot(wrong_type)
    with pytest.raises(ValueError):
        RollingMean.from_snapshot(wrong_version)


def test_ring_buffer_snapshot_schema_and_timestamp_validation() -> None:
    with pytest.raises(ValueError):
        RingBuffer.from_snapshot(RingBufferSnapshot(2, 2, (), ()))
    for timestamp in (-1, True):
        with pytest.raises(ValueError):
            RingBuffer.from_snapshot(RingBufferSnapshot(1, 1, (1.0,), (timestamp,)))


def test_welford_overflow_and_snapshot_invariants() -> None:
    operator = WelfordAccumulator()
    operator.update(1e308)
    result = operator.update(-1e308)
    assert result.status is OperatorStatus.NUMERICALLY_UNSTABLE
    snapshot = WelfordAccumulator().snapshot()
    state = dict(snapshot.state)
    state["mean"] = 1.0
    with pytest.raises(ValueError):
        WelfordAccumulator.from_snapshot(_resigned_snapshot(snapshot, state))
    state = dict(snapshot.state)
    state["m2"] = -1.0
    with pytest.raises(ValueError):
        WelfordAccumulator.from_snapshot(_resigned_snapshot(snapshot, state))


def test_rolling_variance_single_element_eviction_and_snapshot_invariants() -> None:
    operator = RollingVariance(1)
    assert operator.update(2.0).value == 0.0
    assert operator.update(3.0).value == 0.0
    snapshot = RollingVariance(3).snapshot()
    state = dict(snapshot.state)
    state["origin"] = 1.0
    with pytest.raises(ValueError):
        RollingVariance.from_snapshot(_resigned_snapshot(snapshot, state))
    operator = RollingVariance(3)
    operator.update(1.0)
    snapshot = operator.snapshot()
    state = dict(snapshot.state)
    state["origin"] = None
    with pytest.raises(ValueError):
        RollingVariance.from_snapshot(_resigned_snapshot(snapshot, state))
    state = dict(snapshot.state)
    state["mean_delta"] = 100.0
    with pytest.raises(ValueError):
        RollingVariance.from_snapshot(_resigned_snapshot(snapshot, state))
    state = dict(snapshot.state)
    state["m2"] = 100.0
    with pytest.raises(ValueError):
        RollingVariance.from_snapshot(_resigned_snapshot(snapshot, state))


def test_rolling_variance_reset_and_unstable_current() -> None:
    operator = RollingVariance(2, invalid_policy=InvalidInputPolicy.RESET_ON_GAP)
    operator.update(1.0)
    operator.update(2.0)
    result = operator.update(math.nan)
    assert result.status is OperatorStatus.INVALID_INPUT
    assert operator.current().status is OperatorStatus.EMPTY
    operator._buffer.append(1.0)
    operator._buffer.append(2.0)
    operator._m2 = math.inf
    assert operator.current().status is OperatorStatus.NUMERICALLY_UNSTABLE
    assert operator.standard_deviation is None


def test_rolling_covariance_snapshot_invariants_and_reset() -> None:
    snapshot = RollingCovariance(3).snapshot()
    state = dict(snapshot.state)
    state["origin_x"] = 1.0
    with pytest.raises(ValueError):
        RollingCovariance.from_snapshot(_resigned_snapshot(snapshot, state))
    operator = RollingCovariance(3)
    operator.update(1.0, 2.0)
    snapshot = operator.snapshot()
    for field, value in (
        ("origin_x", None),
        ("origin_y", None),
        ("mean_x_delta", 100.0),
        ("mean_y_delta", 100.0),
        ("co_moment", 100.0),
    ):
        state = dict(snapshot.state)
        state[field] = value
        with pytest.raises(ValueError):
            RollingCovariance.from_snapshot(_resigned_snapshot(snapshot, state))
    resetting = RollingCovariance(2, invalid_policy=InvalidInputPolicy.RESET_ON_GAP)
    resetting.update(1.0, 2.0)
    result = resetting.update(3.0, math.inf)
    assert result.status is OperatorStatus.INVALID_INPUT
    assert resetting.current().status is OperatorStatus.EMPTY


def test_rolling_mean_snapshot_rejects_bad_lengths_and_accumulator() -> None:
    operator = RollingMean(3)
    operator.update(1.0)
    snapshot = operator.snapshot()
    state = dict(snapshot.state)
    state["timestamps_ns"] = ()
    with pytest.raises(ValueError):
        RollingMean.from_snapshot(_resigned_snapshot(snapshot, state))
    state = dict(snapshot.state)
    state["sum"] = 999.0
    with pytest.raises(ValueError):
        RollingMean.from_snapshot(_resigned_snapshot(snapshot, state))


def test_rolling_minmax_snapshot_rebuild_and_bad_lengths() -> None:
    operator = RollingMinMax(3)
    for value in (3.0, 1.0, 2.0):
        operator.update(value)
    restored = RollingMinMax.from_snapshot(operator.snapshot())
    assert restored.current().value == (1.0, 3.0)
    snapshot = operator.snapshot()
    state = dict(snapshot.state)
    state["timestamps_ns"] = ()
    with pytest.raises(ValueError):
        RollingMinMax.from_snapshot(_resigned_snapshot(snapshot, state))


def test_rolling_quantile_snapshot_rebuild_and_bad_lengths() -> None:
    operator = RollingQuantile(3, 0.5)
    for value in (3.0, 1.0, 2.0):
        operator.update(value)
    restored = RollingQuantile.from_snapshot(operator.snapshot())
    assert restored.current().value == 2.0
    snapshot = operator.snapshot()
    state = dict(snapshot.state)
    state["values"] = (1.0, 2.0, 3.0, 4.0)
    state["timestamps_ns"] = (None, None, None, None)
    with pytest.raises(ValueError):
        RollingQuantile.from_snapshot(_resigned_snapshot(snapshot, state))


def test_ema_snapshot_validation_reset_and_nonfinite_current() -> None:
    operator = ExponentialMovingAverage(0.5, EmaSeedPolicy.INITIAL_SMA, 2)
    operator.update(1.0)
    snapshot = operator.snapshot()
    state = dict(snapshot.state)
    state["seed_values"] = (1.0, 2.0)
    with pytest.raises(ValueError):
        ExponentialMovingAverage.from_snapshot(_resigned_snapshot(snapshot, state))
    state = dict(snapshot.state)
    state["seed_values"] = ()
    state["value"] = "not-a-number"
    with pytest.raises(ValueError):
        ExponentialMovingAverage.from_snapshot(_resigned_snapshot(snapshot, state))
    first = ExponentialMovingAverage(0.5)
    first._value = math.inf
    assert first.current().status is OperatorStatus.NUMERICALLY_UNSTABLE
    resetting = ExponentialMovingAverage(0.5, invalid_policy=InvalidInputPolicy.RESET_ON_GAP)
    resetting.update(1.0)
    assert resetting.update(None).status is OperatorStatus.INVALID_INPUT
    assert resetting.current().status is OperatorStatus.EMPTY


def test_ewma_variance_overflow_reset_and_snapshot_validation() -> None:
    operator = EWMAVariance(0.5)
    result = operator.update(1e308)
    assert result.status is OperatorStatus.NUMERICALLY_UNSTABLE
    assert operator.current().status is OperatorStatus.NUMERICALLY_UNSTABLE
    snapshot = EWMAVariance(0.5).snapshot()
    state = dict(snapshot.state)
    state["variance"] = -1.0
    with pytest.raises(ValueError):
        EWMAVariance.from_snapshot(_resigned_snapshot(snapshot, state))
    resetting = EWMAVariance(0.5, invalid_policy=InvalidInputPolicy.RESET_ON_GAP)
    resetting.update(1.0)
    assert resetting.update(math.nan).status is OperatorStatus.INVALID_INPUT
    assert resetting.current().status is OperatorStatus.EMPTY


def test_ewma_covariance_overflow_and_snapshot_validation() -> None:
    operator = EWMACovariance(0.5)
    result = operator.update(1e308, 1e308)
    assert result.status is OperatorStatus.NUMERICALLY_UNSTABLE
    assert operator.current().status is OperatorStatus.NUMERICALLY_UNSTABLE
    snapshot = EWMACovariance(0.5).snapshot()
    state = dict(snapshot.state)
    state["covariance"] = "not-a-number"
    with pytest.raises(ValueError):
        EWMACovariance.from_snapshot(_resigned_snapshot(snapshot, state))
    recursive = EWMACovariance(0.5, EWMAMeanTreatment.RECURSIVE_MEAN)
    assert recursive.update(1.0, 2.0).value == 0.0
    assert recursive.update(3.0, 4.0).value > 0.0


def test_operator_snapshot_schema_hash_and_required_fields() -> None:
    snapshot = RollingMean(2).snapshot()
    with pytest.raises(ValueError):
        OperatorSnapshot(
            2,
            snapshot.operator_type,
            snapshot.operator_version,
            snapshot.parameters,
            snapshot.state,
            snapshot.parameter_sha256,
            snapshot.state_sha256,
        )
    with pytest.raises(ValueError):
        OperatorSnapshot(
            1,
            "",
            snapshot.operator_version,
            snapshot.parameters,
            snapshot.state,
            snapshot.parameter_sha256,
            snapshot.state_sha256,
        )
    payload = json.loads(snapshot.to_bytes())
    del payload["schema_version"]
    with pytest.raises(KeyError):
        OperatorSnapshot.from_bytes(json.dumps(payload).encode())
    payload = json.loads(snapshot.to_bytes())
    payload["state"] = []
    with pytest.raises(ValueError):
        OperatorSnapshot.from_bytes(json.dumps(payload).encode())


def test_ewma_zero_mean_explicit_variance_seed_then_recurrence() -> None:
    operator = EWMAVariance(0.94, EWMAMeanTreatment.ZERO_MEAN)
    seeded = operator.seed_zero_mean_variance(0.04, timestamp_ns=30)
    assert seeded.status is OperatorStatus.VALID
    assert seeded.value == pytest.approx(0.04)
    updated = operator.update(0.1, timestamp_ns=31)
    assert updated.value == pytest.approx(0.94 * 0.04 + 0.06 * 0.01)
    restored = EWMAVariance.from_snapshot(operator.snapshot())
    assert restored.current().value == pytest.approx(updated.value)


def test_ewma_zero_mean_seed_rejects_invalid_or_repeated_seed() -> None:
    operator = EWMAVariance(0.94, EWMAMeanTreatment.ZERO_MEAN)
    with pytest.raises(ValueError, match="finite nonnegative"):
        operator.seed_zero_mean_variance(-1.0)
    with pytest.raises(ValueError, match="finite nonnegative"):
        operator.seed_zero_mean_variance(math.inf)
    operator.seed_zero_mean_variance(0.04, timestamp_ns=10)
    with pytest.raises(ValueError, match="before the first update"):
        operator.seed_zero_mean_variance(0.05, timestamp_ns=11)
    recursive = EWMAVariance(0.94, EWMAMeanTreatment.RECURSIVE_MEAN)
    with pytest.raises(ValueError, match="ZERO_MEAN"):
        recursive.seed_zero_mean_variance(0.04)
