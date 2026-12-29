"""Differential tests against independent batch and recurrence references."""

from __future__ import annotations

import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from momentum_research_lab.computation import (
    EWMACovariance,
    EWMAMeanTreatment,
    EWMAVariance,
    ExponentialMovingAverage,
    RollingCovariance,
    RollingVariance,
    WelfordAccumulator,
)


@given(
    values=st.lists(
        st.floats(
            min_value=-1e8,
            max_value=1e8,
            allow_nan=False,
            allow_infinity=False,
        ),
        min_size=1,
        max_size=100,
    )
)
@settings(max_examples=100, deadline=None)
def test_welford_expanding_statistics_match_two_pass_batch_reference(
    values: list[float],
) -> None:
    operator = WelfordAccumulator()
    for index, value in enumerate(values, start=1):
        result = operator.update(value)
        current = values[:index]
        reference_mean = math.fsum(current) / index
        reference_m2 = math.fsum((item - reference_mean) ** 2 for item in current)
        assert result.value == pytest.approx(reference_mean, rel=1e-12, abs=1e-10)
        assert operator.population_variance == pytest.approx(
            reference_m2 / index, rel=1e-10, abs=1e-10
        )
        if index > 1:
            assert operator.sample_variance == pytest.approx(
                reference_m2 / (index - 1), rel=1e-10, abs=1e-10
            )


@given(
    pairs=st.lists(
        st.tuples(
            st.floats(min_value=-1e5, max_value=1e5, allow_nan=False, allow_infinity=False),
            st.floats(min_value=-1e5, max_value=1e5, allow_nan=False, allow_infinity=False),
        ),
        min_size=2,
        max_size=80,
    ),
    window=st.integers(min_value=2, max_value=12),
)
@settings(max_examples=80, deadline=None)
def test_rolling_covariance_matches_independent_two_pass_reference(
    pairs: list[tuple[float, float]], window: int
) -> None:
    operator = RollingCovariance(window, ddof=1)
    for index, pair in enumerate(pairs):
        result = operator.update(*pair)
        current = pairs[max(0, index - window + 1) : index + 1]
        if len(current) < window:
            assert result.value is None
            continue
        xs = [item[0] for item in current]
        ys = [item[1] for item in current]
        mean_x = math.fsum(xs) / window
        mean_y = math.fsum(ys) / window
        reference = math.fsum((x - mean_x) * (y - mean_y) for x, y in current) / (window - 1)
        assert result.value == pytest.approx(reference, rel=1e-9, abs=2e-8)


@given(
    values=st.lists(
        st.floats(min_value=-1e6, max_value=1e6, allow_nan=False, allow_infinity=False),
        min_size=1,
        max_size=100,
    ),
    alpha=st.floats(min_value=0.01, max_value=1.0, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=80, deadline=None)
def test_ema_matches_independent_scalar_recurrence(values: list[float], alpha: float) -> None:
    operator = ExponentialMovingAverage(alpha)
    reference: float | None = None
    for value in values:
        reference = value if reference is None else alpha * value + (1.0 - alpha) * reference
        assert operator.update(value).value == pytest.approx(reference, rel=1e-12, abs=1e-10)


@pytest.mark.parametrize(
    "mean_treatment",
    [EWMAMeanTreatment.ZERO_MEAN, EWMAMeanTreatment.RECURSIVE_MEAN],
)
@given(
    values=st.lists(
        st.floats(min_value=-1e4, max_value=1e4, allow_nan=False, allow_infinity=False),
        min_size=1,
        max_size=100,
    ),
    decay=st.floats(min_value=0.0, max_value=0.99, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=80, deadline=None)
def test_ewma_variance_matches_independent_recurrence(
    values: list[float], decay: float, mean_treatment: EWMAMeanTreatment
) -> None:
    operator = EWMAVariance(decay, mean_treatment)
    reference_mean = 0.0
    reference_variance = 0.0
    for index, value in enumerate(values):
        if index == 0:
            if mean_treatment is EWMAMeanTreatment.RECURSIVE_MEAN:
                reference_mean = value
            else:
                reference_variance = value * value
        elif mean_treatment is EWMAMeanTreatment.ZERO_MEAN:
            reference_variance = decay * reference_variance + (1.0 - decay) * value * value
        else:
            delta = value - reference_mean
            reference_variance = decay * reference_variance + (1.0 - decay) * delta * delta
            reference_mean = decay * reference_mean + (1.0 - decay) * value
        result = operator.update(value)
        assert result.value == pytest.approx(reference_variance, rel=1e-10, abs=1e-10)
        assert operator.mean == pytest.approx(reference_mean, rel=1e-12, abs=1e-10)


@pytest.mark.parametrize(
    "mean_treatment",
    [EWMAMeanTreatment.ZERO_MEAN, EWMAMeanTreatment.RECURSIVE_MEAN],
)
@given(
    pairs=st.lists(
        st.tuples(
            st.floats(min_value=-1e4, max_value=1e4, allow_nan=False, allow_infinity=False),
            st.floats(min_value=-1e4, max_value=1e4, allow_nan=False, allow_infinity=False),
        ),
        min_size=1,
        max_size=100,
    ),
    decay=st.floats(min_value=0.0, max_value=0.99, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=80, deadline=None)
def test_ewma_covariance_matches_independent_pair_recurrence(
    pairs: list[tuple[float, float]],
    decay: float,
    mean_treatment: EWMAMeanTreatment,
) -> None:
    operator = EWMACovariance(decay, mean_treatment)
    mean_x = mean_y = covariance = 0.0
    for index, (x, y) in enumerate(pairs):
        if index == 0:
            if mean_treatment is EWMAMeanTreatment.ZERO_MEAN:
                covariance = x * y
            else:
                mean_x, mean_y = x, y
        elif mean_treatment is EWMAMeanTreatment.ZERO_MEAN:
            covariance = decay * covariance + (1.0 - decay) * x * y
        else:
            dx, dy = x - mean_x, y - mean_y
            covariance = decay * covariance + (1.0 - decay) * dx * dy
            mean_x = decay * mean_x + (1.0 - decay) * x
            mean_y = decay * mean_y + (1.0 - decay) * y
        result = operator.update(x, y)
        assert result.value == pytest.approx(covariance, rel=1e-10, abs=1e-10)
        assert operator.current().value == pytest.approx(covariance, rel=1e-10, abs=1e-10)


def test_adversarial_large_offset_and_alternating_sign_windows_match_batch_reference() -> None:
    sequences = (
        [1e12 + float(index % 5) for index in range(40)],
        [(-1.0) ** index * 1e8 for index in range(40)],
        [7.0] * 40,
        [1.0, math.nextafter(1.0, 2.0), 1.0, math.nextafter(1.0, 0.0)] * 10,
    )
    for values in sequences:
        operator = RollingVariance(7, ddof=0)
        for index, value in enumerate(values):
            result = operator.update(value)
            if index < 6:
                assert result.value is None
                continue
            window = values[index - 6 : index + 1]
            mean = math.fsum(window) / 7
            reference = math.fsum((item - mean) ** 2 for item in window) / 7
            assert result.value == pytest.approx(reference, rel=1e-8, abs=1e-12)


def test_rolling_covariance_is_exactly_zero_when_one_coordinate_is_constant() -> None:
    operator = RollingCovariance(2, ddof=1)
    pairs = (
        (0.0, -0.28207594294177796),
        (0.0, 32768.0),
        (0.0, 0.0),
        (12098.0, 0.0),
    )
    for pair in pairs:
        result = operator.update(*pair)
    assert result.value == 0.0


def test_rolling_covariance_small_window_rebases_after_eviction() -> None:
    operator = RollingCovariance(2, ddof=1)
    pairs = (
        (0.0, -55210.0),
        (1330.0, 20612.0),
        (0.0, 40.28207594294178),
        (1.0, 0.0),
    )
    for index, pair in enumerate(pairs):
        result = operator.update(*pair)
        if index < 1:
            continue
        current = pairs[index - 1 : index + 1]
        xs = [item[0] for item in current]
        ys = [item[1] for item in current]
        mean_x = math.fsum(xs) / 2
        mean_y = math.fsum(ys) / 2
        expected = math.fsum(
            (x - mean_x) * (y - mean_y) for x, y in current
        )
        assert result.value == pytest.approx(expected, rel=1e-12, abs=1e-12)
