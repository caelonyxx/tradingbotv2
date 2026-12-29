"""Independent reference tests for portfolio risk metrics."""

from __future__ import annotations

from math import isclose

import pytest

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.optimization.covariance import (
    CovarianceDiagnostics,
    CovarianceEstimate,
    CovarianceRegularization,
    MissingDataPolicy,
)
from momentum_research_lab.optimization.returns import ReturnConvention
from momentum_research_lab.optimization.risk import RiskCalculationError, portfolio_risk_metrics

A = InstrumentId("BTCUSDT")
B = InstrumentId("ETHUSDT")


def covariance(matrix: tuple[tuple[float, ...], ...]) -> CovarianceEstimate:
    size = len(matrix)
    variances = tuple(matrix[index][index] for index in range(size))
    correlations = tuple(
        tuple(
            None
            if variances[row] == 0 or variances[column] == 0
            else matrix[row][column] / (variances[row] * variances[column]) ** 0.5
            for column in range(size)
        )
        for row in range(size)
    )
    diagnostics = CovarianceDiagnostics(
        30,
        30,
        0,
        0,
        0,
        tuple((instrument_id, 0) for instrument_id in (A, B)[:size]),
        0.0,
        0.0,
        0.0,
        max(variances, default=0.0),
        float("inf") if all(value == 0 for value in variances) else 2.0,
        True,
        False,
    )
    ids = (A, B)[:size]
    return CovarianceEstimate(
        ids,
        matrix,
        matrix,
        correlations,
        variances,
        30,
        TimestampNs(1),
        TimestampNs(30),
        ReturnConvention.SIMPLE,
        __import__(
            "momentum_research_lab.domain.enums", fromlist=["MarketDataInterval"]
        ).MarketDataInterval.ONE_DAY,
        MissingDataPolicy.COMPLETE_CASE,
        365,
        CovarianceRegularization.NONE,
        0.0,
        "a" * 64,
        ("b" * 64, "c" * 64),
        "d" * 64,
        diagnostics,
    )


def test_variance_volatility_and_risk_contributions_match_reference() -> None:
    estimate = covariance(((0.04, 0.01), (0.01, 0.09)))
    metrics = portfolio_risk_metrics((0.6, 0.4), estimate)
    expected_variance = 0.6**2 * 0.04 + 2 * 0.6 * 0.4 * 0.01 + 0.4**2 * 0.09
    expected_volatility = expected_variance**0.5
    assert isclose(metrics.variance, expected_variance, rel_tol=1e-12)
    assert isclose(metrics.volatility, expected_volatility, rel_tol=1e-12)
    assert metrics.marginal_contributions is not None
    assert metrics.component_contributions is not None
    assert isclose(
        sum(metrics.component_contributions), metrics.volatility, rel_tol=1e-12
    )
    assert isclose(
        metrics.annualized_volatility or 0,
        expected_volatility * 365**0.5,
        rel_tol=1e-12,
    )


def test_zero_volatility_has_explicit_undefined_marginal_contributions() -> None:
    metrics = portfolio_risk_metrics((0.5, 0.5), covariance(((0.0, 0.0), (0.0, 0.0))))
    assert metrics.variance == 0
    assert metrics.volatility == 0
    assert metrics.zero_volatility
    assert metrics.marginal_contributions is None
    assert metrics.component_contributions is None
    assert metrics.component_contribution_sum is None


def test_invalid_weight_vector_and_nonfinite_weights_fail() -> None:
    estimate = covariance(((0.04, 0.01), (0.01, 0.09)))
    with pytest.raises(RiskCalculationError, match="does not match"):
        portfolio_risk_metrics((0.5,), estimate)
    with pytest.raises(RiskCalculationError, match="finite numeric"):
        portfolio_risk_metrics((0.5, float("nan")), estimate)


def test_materially_negative_portfolio_variance_is_rejected() -> None:
    invalid = covariance(((0.0, 1.0), (1.0, 0.0)))
    with pytest.raises(RiskCalculationError, match="materially negative"):
        portfolio_risk_metrics((1.0, -1.0), invalid)
