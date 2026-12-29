"""Causal complete-case sample covariance estimation and numerical diagnostics."""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from hashlib import sha256

import numpy as np
from numpy.typing import NDArray

from momentum_research_lab.domain.enums import MarketDataInterval
from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.optimization.returns import ReturnConvention, ReturnObservation


class MissingDataPolicy(StrEnum):
    COMPLETE_CASE = "COMPLETE_CASE"


class CovarianceRegularization(StrEnum):
    NONE = "NONE"
    DIAGONAL_LOADING = "DIAGONAL_LOADING"
    EIGENVALUE_FLOOR = "EIGENVALUE_FLOOR"


class CovarianceFailureCode(StrEnum):
    INVALID_INPUT = "INVALID_INPUT"
    DUPLICATE_OBSERVATION = "DUPLICATE_OBSERVATION"
    MIXED_RETURN_CONVENTION = "MIXED_RETURN_CONVENTION"
    INSUFFICIENT_OBSERVATIONS = "INSUFFICIENT_OBSERVATIONS"
    NON_FINITE_MATRIX = "NON_FINITE_MATRIX"
    NON_PSD_MATRIX = "NON_PSD_MATRIX"
    REGULARIZATION_FAILED = "REGULARIZATION_FAILED"
    NUMERICAL_FAILURE = "NUMERICAL_FAILURE"


class CovarianceEstimationError(ValueError):
    """Structured covariance estimation failure."""

    def __init__(self, code: CovarianceFailureCode, diagnostic: str) -> None:
        super().__init__(diagnostic)
        self.code = code
        self.diagnostic = diagnostic


@dataclass(frozen=True, slots=True)
class CovarianceConfig:
    window_size: int
    minimum_observations: int
    return_convention: ReturnConvention
    frequency: MarketDataInterval = MarketDataInterval.ONE_DAY
    missing_data_policy: MissingDataPolicy = MissingDataPolicy.COMPLETE_CASE
    periods_per_year: int | None = None
    regularization: CovarianceRegularization = CovarianceRegularization.NONE
    regularization_parameter: float = 0.0
    psd_tolerance: float = 1e-12

    def __post_init__(self) -> None:
        if (
            not isinstance(self.window_size, int)
            or isinstance(self.window_size, bool)
            or self.window_size < 2
        ):
            raise ValueError("covariance window_size must be at least two")
        if (
            not isinstance(self.minimum_observations, int)
            or isinstance(self.minimum_observations, bool)
            or self.minimum_observations < 2
            or self.minimum_observations > self.window_size
        ):
            raise ValueError("minimum_observations must be between two and window_size")
        if self.frequency is not MarketDataInterval.ONE_DAY:
            raise ValueError("initial covariance estimator supports daily observations only")
        if self.periods_per_year is not None and (
            not isinstance(self.periods_per_year, int)
            or isinstance(self.periods_per_year, bool)
            or self.periods_per_year <= 0
        ):
            raise ValueError("periods_per_year must be a positive integer when supplied")
        if (
            isinstance(self.regularization_parameter, bool)
            or not math.isfinite(self.regularization_parameter)
            or self.regularization_parameter < 0
        ):
            raise ValueError("regularization_parameter must be finite and nonnegative")
        if (
            isinstance(self.psd_tolerance, bool)
            or not math.isfinite(self.psd_tolerance)
            or self.psd_tolerance <= 0
        ):
            raise ValueError("psd_tolerance must be finite and positive")
        if self.regularization is CovarianceRegularization.NONE:
            if self.regularization_parameter != 0:
                raise ValueError("NONE regularization requires a zero parameter")
        elif self.regularization_parameter <= 0:
            raise ValueError("configured covariance regularization requires a positive parameter")

    @property
    def configuration_hash(self) -> str:
        return sha256(canonical_json_bytes(self)).hexdigest()


@dataclass(frozen=True, slots=True)
class CovarianceDiagnostics:
    input_observation_count: int
    observation_count: int
    future_observation_count: int
    invalid_observation_count: int
    incomplete_timestamp_count: int
    missing_by_instrument: tuple[tuple[InstrumentId, int], ...]
    symmetry_error: float
    raw_minimum_eigenvalue: float
    final_minimum_eigenvalue: float
    maximum_eigenvalue: float
    condition_number: float
    positive_semidefinite: bool
    regularization_applied: bool
    numerical_tolerance: float = 1e-12

    def __post_init__(self) -> None:
        counts = (
            self.input_observation_count,
            self.observation_count,
            self.future_observation_count,
            self.invalid_observation_count,
            self.incomplete_timestamp_count,
        )
        if any(count < 0 for count in counts):
            raise ValueError("covariance diagnostic counts must be nonnegative")
        if self.observation_count > self.input_observation_count:
            raise ValueError("complete observation count cannot exceed input count")
        if any(count < 0 for _, count in self.missing_by_instrument):
            raise ValueError("missing observation counts must be nonnegative")
        if not math.isfinite(self.symmetry_error) or self.symmetry_error < 0:
            raise ValueError("covariance symmetry error must be finite and nonnegative")
        if not math.isfinite(self.numerical_tolerance) or self.numerical_tolerance <= 0:
            raise ValueError("covariance numerical tolerance must be finite and positive")
        if not math.isfinite(self.raw_minimum_eigenvalue):
            raise ValueError("raw minimum eigenvalue must be finite")
        if not math.isfinite(self.final_minimum_eigenvalue):
            raise ValueError("final minimum eigenvalue must be finite")
        if not math.isfinite(self.maximum_eigenvalue):
            raise ValueError("maximum eigenvalue must be finite")
        if math.isnan(self.condition_number) or self.condition_number < 0:
            raise ValueError("condition number must be nonnegative or positive infinity")


@dataclass(frozen=True, slots=True)
class CovarianceEstimate:
    instrument_ids: tuple[InstrumentId, ...]
    raw_covariance_matrix: tuple[tuple[float, ...], ...]
    covariance_matrix: tuple[tuple[float, ...], ...]
    correlation_matrix: tuple[tuple[float | None, ...], ...]
    variances: tuple[float, ...]
    observation_count: int
    window_start: TimestampNs
    window_end: TimestampNs
    return_convention: ReturnConvention
    frequency: MarketDataInterval
    missing_data_policy: MissingDataPolicy
    periods_per_year: int | None
    regularization: CovarianceRegularization
    regularization_parameter: float
    configuration_hash: str
    feature_result_ids: tuple[str, ...]
    lineage_digest: str
    diagnostics: CovarianceDiagnostics

    def __post_init__(self) -> None:
        size = len(self.instrument_ids)
        if size == 0 or self.instrument_ids != tuple(sorted(set(self.instrument_ids), key=str)):
            raise ValueError("covariance instrument IDs must be unique and canonically ordered")
        for matrix in (self.raw_covariance_matrix, self.covariance_matrix, self.correlation_matrix):
            if len(matrix) != size or any(len(row) != size for row in matrix):
                raise ValueError("covariance matrices must match instrument dimensions")
        if len(self.variances) != size:
            raise ValueError("variance vector must match instrument dimensions")
        if self.observation_count < 2:
            raise ValueError("covariance estimate requires at least two observations")
        if self.window_end.value < self.window_start.value:
            raise ValueError("covariance window end cannot precede its start")
        for matrix in (self.raw_covariance_matrix, self.covariance_matrix):
            if any(not math.isfinite(value) for row in matrix for value in row):
                raise ValueError("covariance matrices must contain only finite values")
            matrix_scale = max(
                max(abs(value) for row in matrix for value in row),
                np.finfo(np.float64).tiny,
            )
            if any(
                abs(matrix[row][column] - matrix[column][row])
                > self.diagnostics.numerical_tolerance * matrix_scale
                for row in range(size)
                for column in range(size)
            ):
                raise ValueError("covariance matrices must be symmetric")
        if any(
            value is not None and not math.isfinite(value)
            for row in self.correlation_matrix
            for value in row
        ):
            raise ValueError("correlation matrix values must be finite or explicitly undefined")
        if any(
            self.correlation_matrix[row][column]
            != self.correlation_matrix[column][row]
            for row in range(size)
            for column in range(size)
        ):
            raise ValueError("correlation matrix must be symmetric")
        if any(not math.isfinite(value) or value < 0 for value in self.variances):
            raise ValueError("variance estimates must be finite and nonnegative")
        for digest in (self.configuration_hash, self.lineage_digest):
            if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
                raise ValueError("covariance metadata digests must be lowercase SHA-256")
        if self.feature_result_ids != tuple(sorted(set(self.feature_result_ids))):
            raise ValueError("covariance feature references must be unique and ordered")
        if any(
            len(reference) != 64 or any(char not in "0123456789abcdef" for char in reference)
            for reference in self.feature_result_ids
        ):
            raise ValueError("covariance feature references must be lowercase SHA-256")

    @property
    def annualized_covariance_matrix(self) -> tuple[tuple[float, ...], ...] | None:
        if self.periods_per_year is None:
            return None
        factor = float(self.periods_per_year)
        return tuple(tuple(value * factor for value in row) for row in self.covariance_matrix)


class SampleCovarianceEstimator:
    """Conventional sample covariance over causally available complete-case rows."""

    def __init__(self, configuration: CovarianceConfig) -> None:
        self.configuration = configuration

    def estimate(
        self,
        instrument_ids: tuple[InstrumentId, ...],
        observations: tuple[ReturnObservation, ...],
        *,
        decision_timestamp: TimestampNs,
    ) -> CovarianceEstimate:
        if not instrument_ids or len(instrument_ids) != len(set(instrument_ids)):
            raise CovarianceEstimationError(
                CovarianceFailureCode.INVALID_INPUT,
                "instrument universe must be nonempty and unique",
            )
        ordered_ids = tuple(sorted(instrument_ids, key=str))
        configured = set(ordered_ids)
        if any(item.instrument_id not in configured for item in observations):
            raise CovarianceEstimationError(
                CovarianceFailureCode.INVALID_INPUT,
                "return observation contains an instrument outside the configured universe",
            )
        if any(
            item.convention is not self.configuration.return_convention
            or item.feature_result.interval is not self.configuration.frequency
            for item in observations
        ):
            raise CovarianceEstimationError(
                CovarianceFailureCode.MIXED_RETURN_CONVENTION,
                "return observations do not match configured convention and frequency",
            )
        keys = tuple(
            (item.instrument_id, item.observation_timestamp.value) for item in observations
        )
        if len(keys) != len(set(keys)):
            raise CovarianceEstimationError(
                CovarianceFailureCode.DUPLICATE_OBSERVATION,
                "duplicate instrument/timestamp return observations are not permitted",
            )

        available: dict[tuple[InstrumentId, int], ReturnObservation] = {}
        future_count = 0
        for item in observations:
            if (
                item.observation_timestamp.value > decision_timestamp.value
                or item.available_at.value > decision_timestamp.value
                or item.computed_at.value > decision_timestamp.value
            ):
                future_count += 1
                continue
            available[(item.instrument_id, item.observation_timestamp.value)] = item

        timestamps = sorted({timestamp for _, timestamp in available})
        selected_timestamps = timestamps[-self.configuration.window_size :]
        if not selected_timestamps:
            raise CovarianceEstimationError(
                CovarianceFailureCode.INSUFFICIENT_OBSERVATIONS,
                "no return observations were available by the decision timestamp",
            )

        rows: list[list[float]] = []
        used_feature_ids: list[str] = []
        missing_counts = {instrument_id: 0 for instrument_id in ordered_ids}
        invalid_count = 0
        incomplete_count = 0
        for timestamp in selected_timestamps:
            row: list[float] = []
            row_feature_ids: list[str] = []
            complete = True
            for instrument_id in ordered_ids:
                observation = available.get((instrument_id, timestamp))
                value = None if observation is None else observation.value
                if observation is None or value is None:
                    missing_counts[instrument_id] += 1
                    if observation is not None:
                        invalid_count += 1
                    complete = False
                    continue
                if not math.isfinite(value):
                    raise CovarianceEstimationError(
                        CovarianceFailureCode.NON_FINITE_MATRIX,
                        "valid return observation contains a non-finite value",
                    )
                row.append(value)
                row_feature_ids.append(observation.feature_result_id)
            if complete:
                rows.append(row)
                used_feature_ids.extend(row_feature_ids)
            else:
                incomplete_count += 1

        if len(rows) < self.configuration.minimum_observations:
            raise CovarianceEstimationError(
                CovarianceFailureCode.INSUFFICIENT_OBSERVATIONS,
                (
                    f"complete-case observations {len(rows)} are below configured minimum "
                    f"{self.configuration.minimum_observations}"
                ),
            )

        try:
            returns: NDArray[np.float64] = np.asarray(rows, dtype=np.float64)
            if returns.ndim != 2 or not np.isfinite(returns).all():
                raise CovarianceEstimationError(
                    CovarianceFailureCode.NON_FINITE_MATRIX,
                    "aligned return matrix is not a finite two-dimensional matrix",
                )
            centered = returns - np.mean(returns, axis=0, dtype=np.float64)
            raw_unadjusted = (centered.T @ centered) / float(len(rows) - 1)
            symmetry_error = float(np.max(np.abs(raw_unadjusted - raw_unadjusted.T)))
            raw = (raw_unadjusted + raw_unadjusted.T) * 0.5
            if not np.isfinite(raw).all():
                raise CovarianceEstimationError(
                    CovarianceFailureCode.NON_FINITE_MATRIX,
                    "sample covariance produced non-finite values",
                )
            raw_eigenvalues = np.linalg.eigvalsh(raw)
            raw_minimum = float(raw_eigenvalues[0])
            scale = max(float(np.max(np.abs(raw_eigenvalues))), np.finfo(np.float64).tiny)
            tolerance = self.configuration.psd_tolerance * scale

            if self.configuration.regularization is CovarianceRegularization.NONE:
                final = raw
            elif self.configuration.regularization is CovarianceRegularization.DIAGONAL_LOADING:
                final = raw + self.configuration.regularization_parameter * np.eye(
                    len(ordered_ids), dtype=np.float64
                )
            else:
                eigenvalues, eigenvectors = np.linalg.eigh(raw)
                floored = np.maximum(eigenvalues, self.configuration.regularization_parameter)
                final = (eigenvectors * floored) @ eigenvectors.T
                final = (final + final.T) * 0.5

            if not np.isfinite(final).all():
                raise CovarianceEstimationError(
                    CovarianceFailureCode.REGULARIZATION_FAILED,
                    "configured covariance regularization produced non-finite values",
                )
            final_eigenvalues = np.linalg.eigvalsh(final)
            final_minimum = float(final_eigenvalues[0])
            maximum_eigenvalue = float(final_eigenvalues[-1])
            is_psd = final_minimum >= -tolerance
            if not is_psd:
                code = (
                    CovarianceFailureCode.NON_PSD_MATRIX
                    if self.configuration.regularization is CovarianceRegularization.NONE
                    else CovarianceFailureCode.REGULARIZATION_FAILED
                )
                raise CovarianceEstimationError(
                    code,
                    "covariance matrix is not positive semidefinite within configured tolerance",
                )
            condition_number = float(np.linalg.cond(final))
            variances_array = np.diag(final)
            if np.any(variances_array < -tolerance):
                raise CovarianceEstimationError(
                    CovarianceFailureCode.NON_PSD_MATRIX,
                    "covariance matrix contains a materially negative variance",
                )
            variances_array = np.maximum(variances_array, 0.0)
            standard_deviations = np.sqrt(variances_array)
            correlation: list[tuple[float | None, ...]] = []
            for row_index in range(len(ordered_ids)):
                correlation_row: list[float | None] = []
                for column_index in range(len(ordered_ids)):
                    denominator = standard_deviations[row_index] * standard_deviations[column_index]
                    if denominator == 0:
                        correlation_row.append(None)
                    else:
                        correlation_row.append(float(final[row_index, column_index] / denominator))
                correlation.append(tuple(correlation_row))
        except CovarianceEstimationError:
            raise
        except (FloatingPointError, np.linalg.LinAlgError, OverflowError, ValueError) as exc:
            raise CovarianceEstimationError(
                CovarianceFailureCode.NUMERICAL_FAILURE,
                f"covariance numerical operation failed: {exc}",
            ) from exc

        feature_ids = tuple(sorted(set(used_feature_ids)))
        lineage_digest = sha256(canonical_json_bytes(feature_ids)).hexdigest()
        diagnostics = CovarianceDiagnostics(
            len(observations),
            len(rows),
            future_count,
            invalid_count,
            incomplete_count,
            tuple((instrument_id, missing_counts[instrument_id]) for instrument_id in ordered_ids),
            symmetry_error,
            raw_minimum,
            final_minimum,
            maximum_eigenvalue,
            condition_number,
            is_psd,
            self.configuration.regularization is not CovarianceRegularization.NONE,
            self.configuration.psd_tolerance,
        )
        return CovarianceEstimate(
            ordered_ids,
            tuple(tuple(float(value) for value in row) for row in raw),
            tuple(tuple(float(value) for value in row) for row in final),
            tuple(correlation),
            tuple(float(value) for value in variances_array),
            len(rows),
            TimestampNs(selected_timestamps[0]),
            TimestampNs(selected_timestamps[-1]),
            self.configuration.return_convention,
            self.configuration.frequency,
            self.configuration.missing_data_policy,
            self.configuration.periods_per_year,
            self.configuration.regularization,
            self.configuration.regularization_parameter,
            self.configuration.configuration_hash,
            feature_ids,
            lineage_digest,
            diagnostics,
        )
