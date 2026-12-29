"""Property tests for portfolio risk contribution reconciliation."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from momentum_research_lab.domain.enums import MarketDataInterval
from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.optimization.covariance import (
    CovarianceDiagnostics,
    CovarianceEstimate,
    CovarianceRegularization,
    MissingDataPolicy,
)
from momentum_research_lab.optimization.returns import ReturnConvention
from momentum_research_lab.optimization.risk import portfolio_risk_metrics

A = InstrumentId("BTCUSDT")
B = InstrumentId("ETHUSDT")
C = InstrumentId("SOLUSDT")


@settings(max_examples=50, deadline=None)
@given(
    weights=st.tuples(
        st.floats(min_value=-1.0, max_value=1.0, allow_nan=False, allow_infinity=False),
        st.floats(min_value=-1.0, max_value=1.0, allow_nan=False, allow_infinity=False),
        st.floats(min_value=-1.0, max_value=1.0, allow_nan=False, allow_infinity=False),
    ),
    variances=st.tuples(
        st.floats(min_value=1e-6, max_value=1.0, allow_nan=False, allow_infinity=False),
        st.floats(min_value=1e-6, max_value=1.0, allow_nan=False, allow_infinity=False),
        st.floats(min_value=1e-6, max_value=1.0, allow_nan=False, allow_infinity=False),
    ),
)
def test_diagonal_covariance_risk_contributions_reconcile(
    weights: tuple[float, float, float],
    variances: tuple[float, float, float],
) -> None:
    matrix = tuple(
        tuple(variances[row] if row == column else 0.0 for column in range(3))
        for row in range(3)
    )
    diagnostics = CovarianceDiagnostics(
        10,
        10,
        0,
        0,
        0,
        ((A, 0), (B, 0), (C, 0)),
        0.0,
        min(variances),
        min(variances),
        max(variances),
        max(variances) / min(variances),
        True,
        False,
    )
    estimate = CovarianceEstimate(
        (A, B, C),
        matrix,
        matrix,
        ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
        variances,
        10,
        TimestampNs(1),
        TimestampNs(10),
        ReturnConvention.SIMPLE,
        MarketDataInterval.ONE_DAY,
        MissingDataPolicy.COMPLETE_CASE,
        365,
        CovarianceRegularization.NONE,
        0.0,
        "a" * 64,
        ("b" * 64,),
        "c" * 64,
        diagnostics,
    )
    metrics = portfolio_risk_metrics(weights, estimate)
    if metrics.zero_volatility:
        assert metrics.component_contributions is None
        assert metrics.component_contribution_sum is None
    else:
        assert metrics.component_contributions is not None
        assert metrics.component_contribution_sum is not None
        assert abs(metrics.component_contribution_sum - metrics.volatility) <= 1e-9
