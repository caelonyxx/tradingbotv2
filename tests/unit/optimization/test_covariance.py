from __future__ import annotations

import pytest

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.optimization.covariance import (
    CovarianceEstimatorConfig,
    MissingDataPolicy,
    ReturnObservation,
    estimate_covariance,
    regularize_covariance,
)

A = InstrumentId("ASSET-A")
B = InstrumentId("ASSET-B")


def config(*, annualization_periods: int = 252) -> CovarianceEstimatorConfig:
    return CovarianceEstimatorConfig(
        TimestampNs(1),
        TimestampNs(10),
        TimestampNs(10),
        annualization_periods,
    )


def observations() -> tuple[ReturnObservation, ...]:
    values = ((0.01, 0.02), (0.02, 0.04), (0.03, 0.06))
    result: list[ReturnObservation] = []
    for index, (a_value, b_value) in enumerate(values, start=2):
        timestamp = TimestampNs(index)
        result.extend(
            (
                ReturnObservation(A, timestamp, timestamp, a_value),
                ReturnObservation(B, timestamp, timestamp, b_value),
            )
        )
    return tuple(result)


def test_sample_covariance_matches_independent_reference() -> None:
    estimate = estimate_covariance(
        observations(), (A, B), config(), return_convention="SIMPLE"
    )
    assert estimate.covariance[0][0] == pytest.approx(0.0001, abs=1e-15)
    assert estimate.covariance[0][1] == pytest.approx(0.0002, abs=1e-15)
    assert estimate.covariance[1][1] == pytest.approx(0.0004, abs=1e-15)
    assert estimate.correlation[0][1] == pytest.approx(1.0)
    assert estimate.diagnostics.observation_count == 3
    assert estimate.diagnostics.positive_semidefinite
    assert estimate.instrument_ids == (A, B)


def test_annualization_is_explicit_and_scales_covariance() -> None:
    raw = estimate_covariance(observations(), (A, B), config(), return_convention="SIMPLE")
    annual = estimate_covariance(
        observations(), (A, B), config(), return_convention="SIMPLE", annualize=True
    )
    assert annual.annualized
    assert annual.covariance[0][0] == pytest.approx(raw.covariance[0][0] * 252)


def test_complete_case_policy_drops_incomplete_timestamps_without_fabrication() -> None:
    source = observations() + (
        ReturnObservation(A, TimestampNs(8), TimestampNs(8), 0.04),
    )
    estimate = estimate_covariance(source, (A, B), config(), return_convention="SIMPLE")
    assert estimate.observation_timestamps == (TimestampNs(2), TimestampNs(3), TimestampNs(4))
    assert estimate.diagnostics.missing_data_policy is MissingDataPolicy.COMPLETE_CASE


def test_insufficient_complete_rows_fail_closed() -> None:
    source = observations()[:-1]
    with pytest.raises(ValueError, match="insufficient complete-case"):
        estimate_covariance(source, (A, B), config(), return_convention="SIMPLE")


def test_future_available_observation_is_rejected() -> None:
    source = observations() + (
        ReturnObservation(A, TimestampNs(9), TimestampNs(11), 0.04),
        ReturnObservation(B, TimestampNs(9), TimestampNs(9), 0.08),
    )
    with pytest.raises(ValueError, match="not available"):
        estimate_covariance(source, (A, B), config(), return_convention="SIMPLE")


def test_duplicate_instrument_timestamp_is_rejected() -> None:
    source = observations() + (observations()[0],)
    with pytest.raises(ValueError, match="duplicate"):
        estimate_covariance(source, (A, B), config(), return_convention="SIMPLE")


def test_noncanonical_instrument_order_is_rejected() -> None:
    with pytest.raises(ValueError, match="canonical lexical"):
        estimate_covariance(observations(), (B, A), config(), return_convention="SIMPLE")


def test_unknown_return_convention_is_rejected() -> None:
    with pytest.raises(ValueError, match="return_convention"):
        estimate_covariance(observations(), (A, B), config(), return_convention="UNKNOWN")


def test_constant_return_series_has_undefined_correlation() -> None:
    source = tuple(
        ReturnObservation(instrument, TimestampNs(index), TimestampNs(index), 0.0)
        for index in (2, 3, 4)
        for instrument in (A, B)
    )
    estimate = estimate_covariance(source, (A, B), config(), return_convention="SIMPLE")
    assert estimate.variances == (0.0, 0.0)
    assert estimate.correlation == ((None, None), (None, None))


def test_diagonal_loading_is_explicit_and_recorded() -> None:
    estimate = estimate_covariance(
        observations(), (A, B), config(), return_convention="SIMPLE"
    )
    regularized = regularize_covariance(estimate, 1e-8)
    assert regularized.regularization_lambda == pytest.approx(1e-8)
    assert regularized.covariance[0][0] == pytest.approx(estimate.covariance[0][0] + 1e-8)
    assert regularized.diagnostics.positive_semidefinite


def test_negative_loading_is_rejected() -> None:
    estimate = estimate_covariance(
        observations(), (A, B), config(), return_convention="SIMPLE"
    )
    with pytest.raises(ValueError, match="diagonal_loading"):
        regularize_covariance(estimate, -1e-5)
