"""Property tests for the independent Stage 7.3 risk implementation."""

from __future__ import annotations

import math
from decimal import Decimal

from hypothesis import given, settings
from hypothesis import strategies as st

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.optimization.validation import IndependentRiskValidationEngine

A = InstrumentId("BTCUSDT")
B = InstrumentId("ETHUSDT")


@settings(max_examples=100, deadline=None)
@given(
    weights=st.tuples(
        st.one_of(
            st.floats(min_value=0.05, max_value=1.0, allow_nan=False, allow_infinity=False),
            st.floats(min_value=-1.0, max_value=-0.05, allow_nan=False, allow_infinity=False),
        ),
        st.one_of(
            st.floats(min_value=0.05, max_value=1.0, allow_nan=False, allow_infinity=False),
            st.floats(min_value=-1.0, max_value=-0.05, allow_nan=False, allow_infinity=False),
        ),
    ),
    variances=st.tuples(
        st.floats(min_value=1e-6, max_value=1.0, allow_nan=False, allow_infinity=False),
        st.floats(min_value=1e-6, max_value=1.0, allow_nan=False, allow_infinity=False),
    ),
    covariance_scale=st.floats(
        min_value=0.1, max_value=10.0, allow_nan=False, allow_infinity=False
    ),
)
def test_independent_risk_variance_and_contributions_are_scale_consistent(
    weights: tuple[float, float],
    variances: tuple[float, float],
    covariance_scale: float,
) -> None:
    validator = IndependentRiskValidationEngine()
    target = {
        A: Decimal(str(weights[0])),
        B: Decimal(str(weights[1])),
    }
    matrix = (
        (variances[0], 0.0),
        (0.0, variances[1]),
    )
    baseline = validator._independent_risk_metrics(
        matrix,
        (A, B),
        target,
        365,
    )
    scaled_matrix = (
        (variances[0] * covariance_scale, 0.0),
        (0.0, variances[1] * covariance_scale),
    )
    scaled_covariance = validator._independent_risk_metrics(
        scaled_matrix,
        (A, B),
        target,
        365,
    )
    expected_variance = math.fsum(
        weight * weight * variance
        for weight, variance in zip(weights, variances, strict=True)
    )
    assert math.isclose(
        baseline.variance,
        expected_variance,
        rel_tol=1e-10,
        abs_tol=1e-12,
    )
    assert math.isclose(
        scaled_covariance.variance,
        baseline.variance * covariance_scale,
        rel_tol=1e-10,
        abs_tol=1e-12,
    )
    assert math.isclose(
        scaled_covariance.volatility,
        baseline.volatility * math.sqrt(covariance_scale),
        rel_tol=1e-10,
        abs_tol=1e-12,
    )
    assert baseline.component_contributions is not None
    assert baseline.component_contribution_sum is not None
    assert math.isclose(
        baseline.component_contribution_sum,
        baseline.volatility,
        rel_tol=1e-10,
        abs_tol=1e-12,
    )
    assert scaled_covariance.component_contributions is not None
    assert scaled_covariance.component_contribution_sum is not None
    assert math.isclose(
        scaled_covariance.component_contribution_sum,
        scaled_covariance.volatility,
        rel_tol=1e-10,
        abs_tol=1e-12,
    )
    doubled_weights = {
        instrument_id: weight * Decimal(2)
        for instrument_id, weight in target.items()
    }
    doubled = validator._independent_risk_metrics(
        matrix,
        (A, B),
        doubled_weights,
        365,
    )
    assert math.isclose(
        doubled.variance,
        baseline.variance * 4.0,
        rel_tol=1e-10,
        abs_tol=1e-12,
    )
    assert math.isclose(
        doubled.volatility,
        baseline.volatility * 2.0,
        rel_tol=1e-10,
        abs_tol=1e-12,
    )
    assert doubled.marginal_contributions is not None
    assert baseline.marginal_contributions is not None
    assert all(
        math.isclose(left, right, rel_tol=1e-10, abs_tol=1e-12)
        for left, right in zip(
            doubled.marginal_contributions,
            baseline.marginal_contributions,
            strict=True,
        )
    )
