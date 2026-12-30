from __future__ import annotations

import pytest

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.optimization.risk import calculate_portfolio_risk

A = InstrumentId("ASSET-A")
B = InstrumentId("ASSET-B")


def test_portfolio_variance_and_volatility_match_reference() -> None:
    result = calculate_portfolio_risk(
        (A, B),
        (0.6, 0.4),
        ((0.04, 0.01), (0.01, 0.09)),
    )
    assert result.variance == pytest.approx(0.0336)
    assert result.volatility == pytest.approx(0.1833030277982336)


def test_component_risk_contributions_reconcile_to_volatility() -> None:
    result = calculate_portfolio_risk(
        (A, B),
        (0.6, 0.4),
        ((0.04, 0.01), (0.01, 0.09)),
    )
    assert sum(result.component_contributions) == pytest.approx(result.volatility)
    assert all(value is not None for value in result.marginal_contributions)


def test_zero_volatility_has_explicit_undefined_marginal_contributions() -> None:
    result = calculate_portfolio_risk((A, B), (0.5, 0.5), ((0.0, 0.0), (0.0, 0.0)))
    assert result.variance == 0.0
    assert result.volatility == 0.0
    assert result.marginal_contributions == (None, None)
    assert result.component_contributions == (0.0, 0.0)


def test_nonfinite_weights_are_rejected() -> None:
    with pytest.raises(ValueError, match="finite"):
        calculate_portfolio_risk((A, B), (0.5, float("nan")), ((0.04, 0.0), (0.0, 0.09)))


def test_nonsymmetric_covariance_is_rejected() -> None:
    with pytest.raises(ValueError, match="symmetric"):
        calculate_portfolio_risk((A, B), (0.5, 0.5), ((0.04, 0.01), (0.02, 0.09)))


def test_indefinite_covariance_is_rejected() -> None:
    with pytest.raises(ValueError, match="positive semidefinite"):
        calculate_portfolio_risk((A, B), (0.5, 0.5), ((1.0, 2.0), (2.0, 1.0)))


def test_mismatched_vector_dimensions_are_rejected() -> None:
    with pytest.raises(ValueError, match="dimensions"):
        calculate_portfolio_risk((A, B), (1.0,), ((0.04, 0.0), (0.0, 0.09)))
