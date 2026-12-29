"""Independent portfolio variance, volatility and risk contribution calculations."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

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


def portfolio_risk_metrics(
    weights: tuple[float, ...],
    covariance: CovarianceEstimate,
    *,
    reconciliation_tolerance: float = 1e-10,
) -> PortfolioRiskMetrics:
    """Calculate w'Σw, volatility, MRC and CRC in canonical covariance order."""
    if len(weights) != len(covariance.instrument_ids):
        raise RiskCalculationError("weight vector does not match covariance instrument order")
    if any(
        isinstance(weight, bool)
        or not isinstance(weight, (int, float))
        or not math.isfinite(weight)
        for weight in weights
    ):
        raise RiskCalculationError("portfolio weights must be finite numeric values")
    if (
        isinstance(reconciliation_tolerance, bool)
        or not math.isfinite(reconciliation_tolerance)
        or reconciliation_tolerance <= 0
    ):
        raise RiskCalculationError("risk reconciliation tolerance must be finite and positive")

    weight_vector = np.asarray(weights, dtype=np.float64)
    matrix = np.asarray(covariance.covariance_matrix, dtype=np.float64)
    try:
        variance = float(weight_vector @ matrix @ weight_vector)
    except (FloatingPointError, ValueError) as exc:
        raise RiskCalculationError(f"portfolio variance calculation failed: {exc}") from exc
    scale = float(np.linalg.norm(matrix, ord=2)) * float(np.linalg.norm(weight_vector)) ** 2
    if not math.isfinite(scale):
        raise RiskCalculationError("portfolio risk scale is non-finite")
    tolerance = reconciliation_tolerance * max(scale, np.finfo(np.float64).tiny)
    if not math.isfinite(variance):
        raise RiskCalculationError("portfolio variance is non-finite")
    if variance < -tolerance:
        raise RiskCalculationError("portfolio variance is materially negative")
    variance = max(variance, 0.0)
    volatility = math.sqrt(variance)

    if variance <= tolerance:
        marginal: tuple[float, ...] | None = None
        component: tuple[float, ...] | None = None
        contribution_sum: float | None = None
        zero_volatility = True
    else:
        marginal_array = (matrix @ weight_vector) / volatility
        component_array = weight_vector * marginal_array
        marginal = tuple(float(value) for value in marginal_array)
        component = tuple(float(value) for value in component_array)
        contribution_sum = float(np.sum(component_array))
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
