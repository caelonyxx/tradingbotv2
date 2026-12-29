"""Independent portfolio variance, volatility and risk contribution calculations."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from momentum_research_lab.optimization.covariance import CovarianceEstimate


class RiskCalculationError(ValueError):
    """Invalid portfolio risk input or unreconciled risk calculation."""


@dataclass(frozen=True, slots=True)
class PortfolioRiskMetrics:
    variance: float
    volatility: float
    marginal_contributions: tuple[float, ...] | None
    component_contributions: tuple[float, ...] | None
    component_contribution_sum: float | None
    zero_volatility: bool
    annualized_volatility: float | None


def _validated_arrays(
    weights: tuple[float, ...],
    covariance: CovarianceEstimate,
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    if len(weights) != len(covariance.instrument_ids):
        raise RiskCalculationError("weight vector does not match covariance instrument order")
    if any(
        isinstance(weight, bool)
        or not isinstance(weight, (int, float))
        or not math.isfinite(weight)
        for weight in weights
    ):
        raise RiskCalculationError("portfolio weights must be finite numeric values")
    weight_vector: NDArray[np.float64] = np.asarray(weights, dtype=np.float64)
    matrix: NDArray[np.float64] = np.asarray(
        covariance.covariance_matrix, dtype=np.float64
    )
    if matrix.shape != (len(weights), len(weights)) or not np.isfinite(matrix).all():
        raise RiskCalculationError("covariance matrix dimensions or values are invalid")
    return weight_vector, matrix


def _variance_tolerance(
    weight_vector: NDArray[np.float64],
    matrix: NDArray[np.float64],
    relative_tolerance: float,
) -> float:
    scale = float(np.linalg.norm(matrix, ord=2)) * float(np.linalg.norm(weight_vector)) ** 2
    if not math.isfinite(scale):
        raise RiskCalculationError("portfolio risk scale is non-finite")
    return relative_tolerance * max(scale, np.finfo(np.float64).tiny)


def portfolio_variance(
    weights: tuple[float, ...],
    covariance: CovarianceEstimate,
    *,
    numerical_tolerance: float = 1e-10,
) -> float:
    """Calculate w'Σw with a scale-aware negative-roundoff guard."""
    if (
        isinstance(numerical_tolerance, bool)
        or not math.isfinite(numerical_tolerance)
        or numerical_tolerance <= 0
    ):
        raise RiskCalculationError("risk numerical tolerance must be finite and positive")
    weight_vector, matrix = _validated_arrays(weights, covariance)
    try:
        variance = float(weight_vector @ matrix @ weight_vector)
    except (FloatingPointError, ValueError) as exc:
        raise RiskCalculationError(f"portfolio variance calculation failed: {exc}") from exc
    if not math.isfinite(variance):
        raise RiskCalculationError("portfolio variance is non-finite")
    tolerance = _variance_tolerance(weight_vector, matrix, numerical_tolerance)
    if variance < -tolerance:
        raise RiskCalculationError("portfolio variance is materially negative")
    return max(variance, 0.0)


def portfolio_volatility(
    weights: tuple[float, ...],
    covariance: CovarianceEstimate,
    *,
    numerical_tolerance: float = 1e-10,
) -> float:
    """Calculate portfolio volatility from the validated portfolio variance."""
    return math.sqrt(
        portfolio_variance(weights, covariance, numerical_tolerance=numerical_tolerance)
    )


def marginal_contributions_to_risk(
    weights: tuple[float, ...],
    covariance: CovarianceEstimate,
    *,
    numerical_tolerance: float = 1e-10,
) -> tuple[float, ...] | None:
    """Calculate MRC_i=(Σw)_i/σ; return None when volatility is degenerate."""
    weight_vector, matrix = _validated_arrays(weights, covariance)
    variance = portfolio_variance(
        weights, covariance, numerical_tolerance=numerical_tolerance
    )
    tolerance = _variance_tolerance(weight_vector, matrix, numerical_tolerance)
    if variance <= tolerance:
        return None
    volatility = math.sqrt(variance)
    marginal = (matrix @ weight_vector) / volatility
    if not np.isfinite(marginal).all():
        raise RiskCalculationError("marginal risk contributions are non-finite")
    return tuple(float(value) for value in marginal)


def component_contributions_to_risk(
    weights: tuple[float, ...],
    covariance: CovarianceEstimate,
    *,
    numerical_tolerance: float = 1e-10,
) -> tuple[float, ...] | None:
    """Calculate CRC_i=w_i*MRC_i; return None when volatility is degenerate."""
    marginal = marginal_contributions_to_risk(
        weights, covariance, numerical_tolerance=numerical_tolerance
    )
    if marginal is None:
        return None
    return tuple(
        weight * contribution
        for weight, contribution in zip(weights, marginal, strict=True)
    )


def portfolio_risk_metrics(
    weights: tuple[float, ...],
    covariance: CovarianceEstimate,
    *,
    reconciliation_tolerance: float = 1e-10,
) -> PortfolioRiskMetrics:
    """Calculate and reconcile variance, volatility, MRC and CRC."""
    variance = portfolio_variance(
        weights, covariance, numerical_tolerance=reconciliation_tolerance
    )
    volatility = math.sqrt(variance)
    marginal = marginal_contributions_to_risk(
        weights, covariance, numerical_tolerance=reconciliation_tolerance
    )
    component = component_contributions_to_risk(
        weights, covariance, numerical_tolerance=reconciliation_tolerance
    )
    if marginal is None or component is None:
        contribution_sum: float | None = None
        zero_volatility = True
    else:
        contribution_sum = math.fsum(component)
        if not math.isclose(
            contribution_sum,
            volatility,
            rel_tol=reconciliation_tolerance,
            abs_tol=reconciliation_tolerance * max(1.0, volatility),
        ):
            raise RiskCalculationError(
                "component risk contributions do not reconcile to portfolio volatility"
            )
        zero_volatility = False

    annualized = (
        None
        if covariance.periods_per_year is None
        else volatility * math.sqrt(float(covariance.periods_per_year))
    )
    return PortfolioRiskMetrics(
        variance,
        volatility,
        marginal,
        component,
        contribution_sum,
        zero_volatility,
        annualized,
    )
