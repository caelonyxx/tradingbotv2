"""Mathematical and adversarial tests for the sample covariance estimator."""

from __future__ import annotations

from math import isclose

import pytest

from momentum_research_lab.domain.enums import MarketDataInterval
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    InstrumentId,
    VenueId,
)
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.features.identifiers import FeatureId
from momentum_research_lab.features.metadata import FeatureValueType
from momentum_research_lab.features.results import FeatureResult
from momentum_research_lab.features.validity import FeatureValidity, FeatureValidityStatus
from momentum_research_lab.optimization.covariance import (
    CovarianceConfig,
    CovarianceEstimationError,
    CovarianceFailureCode,
    CovarianceRegularization,
    SampleCovarianceEstimator,
)
from momentum_research_lab.optimization.returns import ReturnConvention, ReturnObservation

A = InstrumentId("BTCUSDT")
B = InstrumentId("ETHUSDT")
C = InstrumentId("SOLUSDT")
DAY_NS = 86_400_000_000_000
BASE = 1_000_000_000_000
HASH_A = "a" * 64
HASH_B = "b" * 64
HASH_C = "c" * 64


def observation(
    instrument_id: InstrumentId,
    timestamp: int,
    value: float | None,
    *,
    convention: ReturnConvention = ReturnConvention.SIMPLE,
    valid: bool = True,
) -> ReturnObservation:
    feature_id, unit = (
        ("price.simple_return.1d", "decimal_return")
        if convention is ReturnConvention.SIMPLE
        else ("price.log_return.1d", "log_return")
    )
    result = FeatureResult.create(
        feature_id=FeatureId(feature_id),
        feature_version="1.0.0",
        instrument_id=instrument_id,
        venue_id=VenueId("BINANCE"),
        interval=MarketDataInterval.ONE_DAY,
        observation_ts_ns=TimestampNs(timestamp),
        available_at_ns=TimestampNs(timestamp + 1),
        computed_at_ns=TimestampNs(timestamp + 2),
        value=value,
        value_type=FeatureValueType.NUMERIC,
        unit=unit,
        validity=(
            FeatureValidity(FeatureValidityStatus.VALID)
            if valid
            else FeatureValidity(
                FeatureValidityStatus.MISSING_OBSERVATION,
                "MISSING_BAR",
                "daily bar was unavailable",
            )
        ),
        parameter_hash=HASH_A,
        configuration_hash=HASH_B,
        numerical_policy_version="1.0.0",
        implementation_version="1.0.0",
        dataset_id=DatasetId("daily-bars"),
        dataset_revision_id=DatasetRevisionId("daily-bars-r1"),
        lineage_digest=HASH_C,
        input_count=2,
        warmup_required=1,
        warmup_observed=1,
    )
    return ReturnObservation.from_feature_result(result)


def config(
    *,
    window_size: int = 4,
    minimum_observations: int = 2,
    convention: ReturnConvention = ReturnConvention.SIMPLE,
    regularization: CovarianceRegularization = CovarianceRegularization.NONE,
    parameter: float = 0.0,
    periods_per_year: int | None = 365,
) -> CovarianceConfig:
    return CovarianceConfig(
        window_size,
        minimum_observations,
        convention,
        periods_per_year=periods_per_year,
        regularization=regularization,
        regularization_parameter=parameter,
    )


def make_rows(
    values: dict[InstrumentId, tuple[float, ...]],
    *,
    base: int = BASE,
    invalid: tuple[InstrumentId, int] | None = None,
) -> tuple[ReturnObservation, ...]:
    rows: list[ReturnObservation] = []
    for instrument_id, series in values.items():
        for index, value in enumerate(series):
            is_invalid = invalid == (instrument_id, index)
            rows.append(
                observation(
                    instrument_id,
                    base + index * DAY_NS,
                    None if is_invalid else value,
                    valid=not is_invalid,
                )
            )
    return tuple(rows)


def decision_after(count: int) -> TimestampNs:
    return TimestampNs(BASE + count * DAY_NS)


def test_sample_covariance_matches_independent_manual_reference() -> None:
    values = {
        A: (0.01, 0.02, 0.03, 0.04),
        B: (0.02, 0.01, 0.04, 0.03),
        C: (0.03, 0.02, 0.01, 0.04),
    }
    estimate = SampleCovarianceEstimator(config(minimum_observations=4)).estimate(
        (C, B, A), make_rows(values), decision_timestamp=decision_after(4)
    )
    columns = tuple(values[instrument_id] for instrument_id in (A, B, C))
    means = tuple(sum(column) / len(column) for column in columns)
    expected = tuple(
        tuple(
            sum(
                (columns[row][index] - means[row])
                * (columns[column][index] - means[column])
                for index in range(4)
            )
            / 3
            for column in range(3)
        )
        for row in range(3)
    )
    assert estimate.instrument_ids == (A, B, C)
    assert estimate.observation_count == 4
    assert estimate.window_start == TimestampNs(BASE)
    assert estimate.window_end == TimestampNs(BASE + 3 * DAY_NS)
    for row in range(3):
        for column in range(3):
            assert isclose(
                estimate.covariance_matrix[row][column],
                expected[row][column],
                rel_tol=1e-12,
                abs_tol=1e-15,
            )
    assert estimate.diagnostics.positive_semidefinite
    assert estimate.diagnostics.symmetry_error <= 1e-15
    assert estimate.annualized_covariance_matrix is not None
    assert isclose(
        estimate.annualized_covariance_matrix[0][0],
        estimate.variances[0] * 365,
        rel_tol=1e-12,
    )


def test_complete_case_policy_drops_missing_rows_without_forward_fill() -> None:
    values = {
        A: (0.01, 0.02, 0.03, 0.04),
        B: (0.02, 0.01, 0.04, 0.03),
    }
    estimate = SampleCovarianceEstimator(
        config(window_size=4, minimum_observations=3)
    ).estimate(
        (A, B),
        make_rows(values, invalid=(B, 1)),
        decision_timestamp=decision_after(4),
    )
    assert estimate.observation_count == 3
    assert estimate.diagnostics.invalid_observation_count == 1
    assert estimate.diagnostics.incomplete_timestamp_count == 1
    assert estimate.diagnostics.missing_by_instrument == ((A, 0), (B, 1))


def test_future_observations_are_excluded_from_covariance() -> None:
    rows = make_rows(
        {A: (0.01, 0.02, 0.03), B: (0.03, 0.02, 0.01)}
    ) + (observation(A, BASE + 3 * DAY_NS, 0.99),)
    estimate = SampleCovarianceEstimator(
        config(window_size=3, minimum_observations=3)
    ).estimate((A, B), rows, decision_timestamp=decision_after(3))
    assert estimate.observation_count == 3
    assert estimate.diagnostics.future_observation_count == 1
    assert estimate.window_end == TimestampNs(BASE + 2 * DAY_NS)


def test_duplicate_instrument_timestamp_is_rejected() -> None:
    rows = make_rows({A: (0.01, 0.02), B: (0.02, 0.01)})
    with pytest.raises(CovarianceEstimationError) as error:
        SampleCovarianceEstimator(config()).estimate(
            (A, B), rows + (rows[0],), decision_timestamp=decision_after(2)
        )
    assert error.value.code is CovarianceFailureCode.DUPLICATE_OBSERVATION


def test_mixed_return_conventions_are_rejected() -> None:
    rows = (
        observation(A, BASE, 0.01),
        observation(B, BASE, 0.02, convention=ReturnConvention.LOGARITHMIC),
    )
    with pytest.raises(CovarianceEstimationError) as error:
        SampleCovarianceEstimator(config()).estimate(
            (A, B), rows, decision_timestamp=decision_after(1)
        )
    assert error.value.code is CovarianceFailureCode.MIXED_RETURN_CONVENTION


def test_insufficient_complete_case_rows_fail_explicitly() -> None:
    rows = make_rows(
        {A: (0.01, 0.02, 0.03), B: (0.02, 0.03, 0.04)},
        invalid=(B, 0),
    )
    with pytest.raises(CovarianceEstimationError) as error:
        SampleCovarianceEstimator(
            config(window_size=3, minimum_observations=3)
        ).estimate((A, B), rows, decision_timestamp=decision_after(3))
    assert error.value.code is CovarianceFailureCode.INSUFFICIENT_OBSERVATIONS


def test_diagonal_loading_regularizes_singular_covariance_deterministically() -> None:
    rows = make_rows(
        {A: (0.01, 0.02, 0.03), B: (0.02, 0.04, 0.06)}
    )
    estimate = SampleCovarianceEstimator(
        config(
            window_size=3,
            minimum_observations=3,
            regularization=CovarianceRegularization.DIAGONAL_LOADING,
            parameter=1e-8,
        )
    ).estimate((A, B), rows, decision_timestamp=decision_after(3))
    assert estimate.diagnostics.regularization_applied
    assert estimate.diagnostics.positive_semidefinite
    assert estimate.diagnostics.final_minimum_eigenvalue > 0
    assert estimate.diagnostics.condition_number < float("inf")


def test_eigenvalue_floor_is_explicit_and_recorded() -> None:
    rows = make_rows(
        {A: (0.01, 0.02, 0.03), B: (0.02, 0.04, 0.06)}
    )
    estimate = SampleCovarianceEstimator(
        config(
            window_size=3,
            minimum_observations=3,
            regularization=CovarianceRegularization.EIGENVALUE_FLOOR,
            parameter=1e-6,
        )
    ).estimate((A, B), rows, decision_timestamp=decision_after(3))
    assert estimate.regularization is CovarianceRegularization.EIGENVALUE_FLOOR
    assert estimate.regularization_parameter == 1e-6
    assert estimate.diagnostics.final_minimum_eigenvalue >= 1e-6 * (1 - 1e-8)


def test_zero_variance_correlation_is_explicitly_undefined() -> None:
    rows = make_rows({A: (0.01, 0.01, 0.01), B: (0.01, 0.02, 0.03)})
    estimate = SampleCovarianceEstimator(
        config(window_size=3, minimum_observations=3)
    ).estimate((A, B), rows, decision_timestamp=decision_after(3))
    assert estimate.variances[0] == 0
    assert estimate.correlation_matrix[0] == (None, None)
    assert estimate.correlation_matrix[1][0] is None


def test_window_uses_latest_configured_observation_timestamps() -> None:
    rows = make_rows(
        {A: (0.01, 0.02, 0.03, 0.04, 0.05), B: (0.02, 0.03, 0.04, 0.05, 0.06)}
    )
    estimate = SampleCovarianceEstimator(
        config(window_size=3, minimum_observations=3)
    ).estimate((A, B), rows, decision_timestamp=decision_after(5))
    assert estimate.observation_count == 3
    assert estimate.window_start == TimestampNs(BASE + 2 * DAY_NS)
    assert estimate.window_end == TimestampNs(BASE + 4 * DAY_NS)


def test_covariance_configuration_rejects_invalid_regularization() -> None:
    with pytest.raises(ValueError, match="positive parameter"):
        config(
            regularization=CovarianceRegularization.DIAGONAL_LOADING,
            parameter=0.0,
        )
