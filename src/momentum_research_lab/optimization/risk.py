"""Independently testable portfolio variance and risk-contribution calculations."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite, sqrt

from momentum_research_lab.domain.identifiers import InstrumentId


@dataclass(frozen=True, slots=True)
class PortfolioRiskMetrics:
    """Portfolio risk metrics in the exact order of the supplied instruments."""

    instrument_ids: tuple[InstrumentId, ...]
    weights: tuple[float, ...]
    variance: float
    volatility: float
    marginal_contributions: tuple[float | None, ...]
    component_contributions: tuple[float, ...]
    covariance_matrix: tuple[tuple[float, ...], ...]
    numerical_tolerance: float

    def __post_init__(self) -> None:
        size = len(self.instrument_ids)
        if size == 0 or len(set(self.instrument_ids)) != size:
            raise ValueError("risk metrics require unique instrument identifiers")
        if len(self.weights) != size:
            raise ValueError("weight vector does not match instrument ordering")
        if len(self.marginal_contributions) != size:
            raise ValueError("marginal risk vector does not match instrument ordering")
        if len(self.component_contributions) != size:
            raise ValueError("component risk vector does not match instrument ordering")
        if len(self.covariance_matrix) != size or any(
            len(row) != size for row in self.covariance_matrix
        ):
            raise ValueError("covariance dimensions do not match instrument ordering")


def calculate_portfolio_risk(
    instrument_ids: tuple[InstrumentId, ...],
    weights: tuple[float, ...],
    covariance: tuple[tuple[float, ...], ...],
    *,
    numerical_tolerance: float = 1e-12,
) -> PortfolioRiskMetrics:
    """Calculate variance, volatility, MRC and CRC from a validated covariance matrix.

    MRC is d(sigma_p)/d(w_i) = (Sigma w)_i / sigma_p.
    CRC is w_i * MRC_i. For a zero-volatility portfolio, MRC is undefined
    and represented by None; component contributions are exactly zero.
    """
    size = len(instrument_ids)
    if size == 0 or len(set(instrument_ids)) != size:
        raise ValueError("at least one unique instrument is required")
    if len(weights) != size:
        raise ValueError("weight vector dimensions do not match instrument ordering")
    if len(covariance) != size or any(len(row) != size for row in covariance):
        raise ValueError("covariance matrix dimensions do not match instrument ordering")
    if not isfinite(numerical_tolerance) or numerical_tolerance < 0:
        raise ValueError("numerical_tolerance must be finite and nonnegative")
    if any(not isfinite(value) for value in weights):
        raise ValueError("portfolio weights must be finite")
    if any(not isfinite(value) for row in covariance for value in row):
        raise ValueError("covariance matrix must contain only finite values")
    scale = max(1.0, *(abs(value) for row in covariance for value in row))
    if any(
        abs(covariance[i][j] - covariance[j][i]) > numerical_tolerance * scale
        for i in range(size)
        for j in range(size)
    ):
        raise ValueError("covariance matrix must be symmetric")
    # A Cholesky factorization is not used because valid covariance matrices may be singular.
    # The eigenvalue test accepts only round-off-sized negative eigenvalues.
    import numpy as np

    matrix = np.asarray(covariance, dtype=np.float64)
    eigenvalues = np.linalg.eigvalsh((matrix + matrix.T) / 2.0)
    if float(eigenvalues[0]) < -(numerical_tolerance * scale):
        raise ValueError("covariance matrix must be positive semidefinite")
    vector = np.asarray(weights, dtype=np.float64)
    product = matrix @ vector
    variance = float(vector @ product)
    variance_tolerance = numerical_tolerance * max(1.0, abs(variance), scale)
    if variance < -variance_tolerance:
        raise ArithmeticError("portfolio variance is materially negative")
    if variance < 0.0:
        variance = 0.0
    volatility = sqrt(variance)
    if volatility == 0.0:
        marginal: tuple[float | None, ...] = tuple(None for _ in range(size))
        component = tuple(0.0 for _ in range(size))
    else:
        marginal = tuple(float(value / volatility) for value in product)
        component = tuple(
            float(weights[index] * marginal[index]) for index in range(size)
        )
        reconciliation = sum(component)
        if abs(reconciliation - volatility) > numerical_tolerance * max(1.0, volatility):
            raise ArithmeticError("component risk contributions do not reconcile to volatility")
    return PortfolioRiskMetrics(
        instrument_ids=instrument_ids,
        weights=weights,
        variance=variance,
        volatility=volatility,
        marginal_contributions=marginal,
        component_contributions=component,
        covariance_matrix=covariance,
        numerical_tolerance=numerical_tolerance,
    )
