"""Stage 8.4 adversarial numerical stress and sensitivity verification."""

from __future__ import annotations

import math

from momentum_research_lab.computation import (
    InvalidInputPolicy,
    OperatorStatus,
    RollingCovariance,
    RollingMean,
    RollingVariance,
)


def _scalar(value: float | tuple[float, float] | None) -> float:
    assert isinstance(value, float)
    return value


def _centered_variance(values: tuple[float, ...], ddof: int = 1) -> float:
    origin = values[0]
    deltas = tuple(value - origin for value in values)
    mean_delta = math.fsum(deltas) / len(deltas)
    return math.fsum((value - mean_delta) ** 2 for value in deltas) / (len(values) - ddof)


def _centered_covariance(xs: tuple[float, ...], ys: tuple[float, ...], ddof: int = 1) -> float:
    origin_x, origin_y = xs[0], ys[0]
    dx = tuple(value - origin_x for value in xs)
    dy = tuple(value - origin_y for value in ys)
    mean_x = math.fsum(dx) / len(dx)
    mean_y = math.fsum(dy) / len(dy)
    return math.fsum(
        (x - mean_x) * (y - mean_y) for x, y in zip(dx, dy, strict=True)
    ) / (len(xs) - ddof)


def test_long_horizon_rolling_operators_match_independent_centered_references() -> None:
    mean_window = 17
    variance_window = 31
    covariance_window = 29
    rolling_mean = RollingMean(mean_window)
    rolling_variance = RollingVariance(variance_window, ddof=1)
    rolling_covariance = RollingCovariance(covariance_window, ddof=1)
    mean_values: list[float] = []
    variance_values: list[float] = []
    x_values: list[float] = []
    y_values: list[float] = []

    for index in range(700):
        mean_value = 1e12 + ((index * 13) % 23 - 11) * 0.125
        variance_value = 1e12 + ((index * 7) % 19 - 9) * 0.125
        x_value = 1e12 + ((index * 7) % 19 - 9) * 0.125
        y_value = -1e12 + 0.75 * (x_value - 1e12) + ((index * 11) % 13 - 6) * 0.0625

        mean_values.append(mean_value)
        variance_values.append(variance_value)
        x_values.append(x_value)
        y_values.append(y_value)

        mean_result = rolling_mean.update(mean_value, index)
        variance_result = rolling_variance.update(variance_value, index)
        covariance_result = rolling_covariance.update(x_value, y_value, index)

        if len(mean_values) >= mean_window:
            expected_mean = math.fsum(mean_values[-mean_window:]) / mean_window
            assert mean_result.status is OperatorStatus.VALID
            assert math.isclose(
                _scalar(mean_result.value), expected_mean, rel_tol=1e-14, abs_tol=1e-3
            )
        if len(variance_values) >= variance_window:
            expected_variance = _centered_variance(tuple(variance_values[-variance_window:]))
            assert variance_result.status is OperatorStatus.VALID
            assert math.isclose(
                _scalar(variance_result.value), expected_variance, rel_tol=1e-9, abs_tol=1e-12
            )
        if len(x_values) >= covariance_window:
            expected_covariance = _centered_covariance(
                tuple(x_values[-covariance_window:]),
                tuple(y_values[-covariance_window:]),
            )
            assert covariance_result.status is OperatorStatus.VALID
            assert math.isclose(
                _scalar(covariance_result.value),
                expected_covariance,
                rel_tol=1e-9,
                abs_tol=1e-12,
            )


def test_rebase_boundary_snapshot_restore_preserves_rolling_outputs() -> None:
    operator = RollingVariance(23, ddof=1)
    observations = tuple(
        1e12 + ((index * 17) % 31 - 15) * 0.25 for index in range(320)
    )
    for index, value in enumerate(observations[:257]):
        operator.update(value, index)

    restored = RollingVariance.from_snapshot(operator.snapshot())
    assert restored.current() == operator.current()
    for index, value in enumerate(observations[257:], start=257):
        original_result = operator.update(value, index)
        restored_result = restored.update(value, index)
        assert restored_result == original_result


def test_rolling_mean_sensitivity_is_local_and_disappears_after_eviction() -> None:
    baseline = RollingMean(5)
    perturbed = RollingMean(5)
    values = (1.0, 2.0, 3.0, 4.0, 5.0)
    baseline_result = perturbed_result = None
    for index, value in enumerate(values):
        baseline_result = baseline.update(value, index)
        perturbed_result = perturbed.update(value + (0.5 if index == 2 else 0.0), index)

    assert baseline_result is not None and perturbed_result is not None
    delta = _scalar(perturbed_result.value) - _scalar(baseline_result.value)
    assert math.isclose(delta, 0.1)

    for index, value in enumerate((6.0, 7.0, 8.0), start=5):
        baseline_result = baseline.update(value, index)
        perturbed_result = perturbed.update(value, index)
    assert baseline_result is not None and perturbed_result is not None
    assert perturbed_result.value == baseline_result.value


def test_invalid_gap_policies_do_not_retain_pre_gap_rolling_state() -> None:
    skipping = RollingMean(3, InvalidInputPolicy.SKIP_INVALID)
    resetting = RollingMean(3, InvalidInputPolicy.RESET_ON_GAP)
    for index, value in enumerate((1.0, 2.0)):
        skipping.update(value, index)
        resetting.update(value, index)

    assert skipping.update(float("nan"), 2).status is OperatorStatus.INVALID_INPUT
    assert resetting.update(float("nan"), 2).status is OperatorStatus.INVALID_INPUT
    for index, value in enumerate((10.0, 20.0, 30.0), start=3):
        skipped = skipping.update(value, index)
        reset = resetting.update(value, index)

    assert skipped.value == 20.0
    assert reset.value == 20.0
    assert skipping.invalid_input_count == 1
    assert resetting.invalid_input_count == 1
    assert skipping.accepted_count == 5
    assert resetting.accepted_count == 3
