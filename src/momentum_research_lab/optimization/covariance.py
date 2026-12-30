"""Causal, deterministic return and covariance estimation primitives.

The module deliberately supports one explicit missing-data policy (complete-case
alignment). It never fills or fabricates observations. Matrices are serialized as
immutable tuples so finalized estimates cannot be mutated by downstream consumers.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

import numpy as np
from numpy.typing import NDArray

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import TimestampNs


class MissingDataPolicy(StrEnum):
    """Explicit alignment policy for multi-instrument return observations."""

    COMPLETE_CASE = "COMPLETE_CASE"


@dataclass(frozen=True, slots=True)
class ReturnObservation:
    """One simple or logarithmic return with event and knowledge timestamps."""

    instrument_id: InstrumentId
    observed_at: TimestampNs
    available_at: TimestampNs
    value: float

    def __post_init__(self) -> None:
        if isinstance(self.value, bool) or not isfinite(self.value):
            raise ValueError("return observation must be finite")
        if self.available_at.value < self.observed_at.value:
            raise ValueError("return availability cannot precede its observation")


@dataclass(frozen=True, slots=True)
class CovarianceEstimatorConfig:
    """Point-in-time covariance estimation and annualization policy."""

    window_start: TimestampNs
    window_end: TimestampNs
    decision_timestamp: TimestampNs
    annualization_periods: int
    minimum_observations: int = 2
    missing_data_policy: MissingDataPolicy = MissingDataPolicy.COMPLETE_CASE
    numeric_tolerance: float = 1e-12

    def __post_init__(self) -> None:
        if self.window_start.value > self.window_end.value:
            raise ValueError("covariance window start must not exceed its end")
        if self.window_end.value > self.decision_timestamp.value:
            raise ValueError("covariance window cannot end after the decision timestamp")
        if (
            isinstance(self.annualization_periods, bool)
            or not isinstance(self.annualization_periods, int)
            or self.annualization_periods <= 0
        ):
            raise ValueError("annualization_periods must be positive")
        if (
            isinstance(self.minimum_observations, bool)
            or not isinstance(self.minimum_observations, int)
            or self.minimum_observations < 2
        ):
            raise ValueError("sample covariance requires at least two observations")
        if not isinstance(self.missing_data_policy, MissingDataPolicy):
            raise TypeError("missing_data_policy must use MissingDataPolicy")
        if not isfinite(self.numeric_tolerance) or self.numeric_tolerance < 0:
            raise ValueError("numeric_tolerance must be finite and nonnegative")


@dataclass(frozen=True, slots=True)
class CovarianceDiagnostics:
    """Numerical and sample diagnostics retained with an estimate."""

    observation_count: int
    per_instrument_observation_counts: tuple[tuple[InstrumentId, int], ...]
    minimum_eigenvalue: float
    maximum_eigenvalue: float
    condition_number: float
    positive_semidefinite: bool
    matrix_symmetric: bool
    annualization_periods: int
    missing_data_policy: MissingDataPolicy


@dataclass(frozen=True, slots=True)
class CovarianceEstimate:
    """Immutable covariance and correlation estimates in canonical instrument order."""

    instrument_ids: tuple[InstrumentId, ...]
    covariance: tuple[tuple[float, ...], ...]
    correlation: tuple[tuple[float | None, ...], ...]
    variances: tuple[float, ...]
    observation_timestamps: tuple[TimestampNs, ...]
    window_start: TimestampNs
    window_end: TimestampNs
    decision_timestamp: TimestampNs
    return_convention: str
    annualized: bool
    regularization_lambda: float
    diagnostics: CovarianceDiagnostics

    def __post_init__(self) -> None:
        size = len(self.instrument_ids)
        if size == 0 or len(set(self.instrument_ids)) != size:
            raise ValueError("covariance estimate requires unique instruments")
        if len(self.covariance) != size or any(len(row) != size for row in self.covariance):
            raise ValueError("covariance matrix dimensions do not match instrument ordering")
        if len(self.correlation) != size or any(len(row) != size for row in self.correlation):
            raise ValueError("correlation matrix dimensions do not match instrument ordering")
        if len(self.variances) != size:
            raise ValueError("variance vector dimensions do not match instrument ordering")


def _matrix_tuple(matrix: NDArray[np.float64]) -> tuple[tuple[float, ...], ...]:
    return tuple(tuple(float(value) for value in row) for row in matrix.tolist())


def _validate_instrument_order(instrument_ids: tuple[InstrumentId, ...]) -> None:
    if not instrument_ids:
        raise ValueError("at least one instrument is required")
    if len(instrument_ids) != len(set(instrument_ids)):
        raise ValueError("instrument identifiers must be unique")
    if instrument_ids != tuple(sorted(instrument_ids, key=str)):
        raise ValueError("instrument identifiers must use canonical lexical ordering")


def _covariance_diagnostics(
    matrix: NDArray[np.float64],
    observation_count: int,
    instrument_ids: tuple[InstrumentId, ...],
    annualization_periods: int,
    missing_data_policy: MissingDataPolicy,
    tolerance: float,
) -> CovarianceDiagnostics:
    if matrix.ndim != 2 or matrix.shape[0] != matrix.shape[1] or matrix.shape[0] == 0:
        raise ValueError("covariance matrix must be nonempty and square")
    if not np.isfinite(matrix).all():
        raise ValueError("covariance matrix contains non-finite values")
    scale = max(1.0, float(np.max(np.abs(matrix))))
    symmetric = bool(np.allclose(matrix, matrix.T, rtol=0.0, atol=tolerance * scale))
    if not symmetric:
        raise ValueError("covariance matrix is not symmetric within configured tolerance")
    symmetric_matrix = (matrix + matrix.T) / 2.0
    eigenvalues = np.linalg.eigvalsh(symmetric_matrix)
    minimum = float(eigenvalues[0])
    maximum = float(eigenvalues[-1])
    psd = minimum >= -(tolerance * scale)
    if not psd:
        raise ValueError("covariance matrix is not positive semidefinite")
    condition = float(np.linalg.cond(symmetric_matrix))
    return CovarianceDiagnostics(
        observation_count=observation_count,
        per_instrument_observation_counts=tuple(
            (item, observation_count) for item in instrument_ids
        ),
        minimum_eigenvalue=minimum,
        maximum_eigenvalue=maximum,
        condition_number=condition,
        positive_semidefinite=psd,
        matrix_symmetric=symmetric,
        annualization_periods=annualization_periods,
        missing_data_policy=missing_data_policy,
    )


def estimate_covariance(
    observations: Iterable[ReturnObservation],
    instrument_ids: tuple[InstrumentId, ...],
    config: CovarianceEstimatorConfig,
    *,
    return_convention: str,
    annualize: bool = False,
) -> CovarianceEstimate:
    """Estimate sample covariance using only complete, point-in-time aligned rows.

    The sample covariance denominator is T-1. Annualization, when requested,
    multiplies covariance by the explicitly configured number of periods per year.
    """
    _validate_instrument_order(instrument_ids)
    if return_convention not in {"SIMPLE", "LOG"}:
        raise ValueError("return_convention must be explicitly SIMPLE or LOG")
    rows: dict[int, dict[InstrumentId, float]] = {}
    seen: set[tuple[InstrumentId, int]] = set()
    configured = set(instrument_ids)
    for item in observations:
        timestamp = item.observed_at.value
        if item.instrument_id not in configured:
            raise ValueError("return observation references an instrument outside the universe")
        if timestamp < config.window_start.value or timestamp > config.window_end.value:
            continue
        if item.available_at.value > config.decision_timestamp.value:
            raise ValueError("return observation was not available at the decision timestamp")
        key = (item.instrument_id, timestamp)
        if key in seen:
            raise ValueError("duplicate instrument return observation at one timestamp")
        seen.add(key)
        rows.setdefault(timestamp, {})[item.instrument_id] = item.value

    complete_rows = [
        (timestamp, row)
        for timestamp, row in sorted(rows.items())
        if set(row) == configured
    ]
    if len(complete_rows) < config.minimum_observations:
        raise ValueError(
            "insufficient complete-case return observations for sample covariance"
        )
    matrix = np.asarray(
        [[row[instrument_id] for instrument_id in instrument_ids] for _, row in complete_rows],
        dtype=np.float64,
    )
    if matrix.ndim != 2 or not np.isfinite(matrix).all():
        raise ValueError("aligned return matrix is invalid or non-finite")
    covariance = np.asarray(np.cov(matrix, rowvar=False, ddof=1), dtype=np.float64)
    covariance = np.atleast_2d(covariance)
    if annualize:
        covariance = covariance * float(config.annualization_periods)
    diagnostics = _covariance_diagnostics(
        covariance,
        len(complete_rows),
        instrument_ids,
        config.annualization_periods,
        config.missing_data_policy,
        config.numeric_tolerance,
    )
    variances = tuple(float(covariance[index, index]) for index in range(len(instrument_ids)))
    correlation_values: list[list[float | None]] = []
    for i in range(len(instrument_ids)):
        row_values: list[float | None] = []
        for j in range(len(instrument_ids)):
            denominator = float(np.sqrt(covariance[i, i]) * np.sqrt(covariance[j, j]))
            row_values.append(
                None if denominator == 0.0 else float(covariance[i, j] / denominator)
            )
        correlation_values.append(row_values)
    return CovarianceEstimate(
        instrument_ids=instrument_ids,
        covariance=_matrix_tuple(covariance),
        correlation=tuple(tuple(row) for row in correlation_values),
        variances=variances,
        observation_timestamps=tuple(TimestampNs(timestamp) for timestamp, _ in complete_rows),
        window_start=config.window_start,
        window_end=config.window_end,
        decision_timestamp=config.decision_timestamp,
        return_convention=return_convention,
        annualized=annualize,
        regularization_lambda=0.0,
        diagnostics=diagnostics,
    )


def regularize_covariance(
    estimate: CovarianceEstimate,
    diagonal_loading: float,
    *,
    numeric_tolerance: float = 1e-12,
) -> CovarianceEstimate:
    """Apply explicit diagonal loading; never replace a defective matrix silently."""
    if not isfinite(numeric_tolerance) or numeric_tolerance < 0:
        raise ValueError("numeric_tolerance must be finite and nonnegative")
    if not isfinite(diagonal_loading) or diagonal_loading < 0:
        raise ValueError("diagonal_loading must be finite and nonnegative")
    matrix = np.asarray(estimate.covariance, dtype=np.float64)
    if not np.isfinite(matrix).all():
        raise ValueError("cannot regularize a non-finite covariance matrix")
    if not np.allclose(matrix, matrix.T, rtol=0.0, atol=numeric_tolerance):
        raise ValueError("cannot regularize a nonsymmetric covariance matrix")
    eigenvalues = np.linalg.eigvalsh((matrix + matrix.T) / 2.0)
    scale = max(1.0, float(np.max(np.abs(matrix))))
    if float(eigenvalues[0]) < -(numeric_tolerance * scale):
        raise ValueError("cannot regularize a materially indefinite covariance matrix")
    regularized = matrix + diagonal_loading * np.eye(matrix.shape[0], dtype=np.float64)
    diagnostics = _covariance_diagnostics(
        regularized,
        estimate.diagnostics.observation_count,
        estimate.instrument_ids,
        estimate.diagnostics.annualization_periods,
        estimate.diagnostics.missing_data_policy,
        numeric_tolerance,
    )
    variances = tuple(float(regularized[i, i]) for i in range(regularized.shape[0]))
    correlation: list[list[float | None]] = []
    for i in range(regularized.shape[0]):
        values: list[float | None] = []
        for j in range(regularized.shape[1]):
            denominator = float(np.sqrt(regularized[i, i]) * np.sqrt(regularized[j, j]))
            values.append(None if denominator == 0.0 else float(regularized[i, j] / denominator))
        correlation.append(values)
    return CovarianceEstimate(
        instrument_ids=estimate.instrument_ids,
        covariance=_matrix_tuple(regularized),
        correlation=tuple(tuple(row) for row in correlation),
        variances=variances,
        observation_timestamps=estimate.observation_timestamps,
        window_start=estimate.window_start,
        window_end=estimate.window_end,
        decision_timestamp=estimate.decision_timestamp,
        return_convention=estimate.return_convention,
        annualized=estimate.annualized,
        regularization_lambda=estimate.regularization_lambda + diagonal_loading,
        diagnostics=diagnostics,
    )
