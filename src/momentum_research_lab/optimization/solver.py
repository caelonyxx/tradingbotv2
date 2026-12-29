"""Deterministic SciPy SLSQP solver abstraction and convergence diagnostics."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import numpy as np
import scipy  # type: ignore[import-untyped]
from numpy.typing import NDArray
from scipy.optimize import minimize  # type: ignore[import-untyped]


class SolverStatus(StrEnum):
    OPTIMAL = "OPTIMAL"
    ACCEPTABLE_CONVERGED = "ACCEPTABLE_CONVERGED"
    INFEASIBLE = "INFEASIBLE"
    ITERATION_LIMIT = "ITERATION_LIMIT"
    NUMERICAL_FAILURE = "NUMERICAL_FAILURE"
    INVALID_INPUT = "INVALID_INPUT"
    SOLVER_FAILURE = "SOLVER_FAILURE"


@dataclass(frozen=True, slots=True)
class SolverConfiguration:
    maximum_iterations: int = 1_000
    function_tolerance: float = 1e-10
    constraint_tolerance: float = 1e-8
    maximum_active_set_combinations: int = 4_096

    def __post_init__(self) -> None:
        if (
            not isinstance(self.maximum_iterations, int)
            or isinstance(self.maximum_iterations, bool)
            or self.maximum_iterations <= 0
        ):
            raise ValueError("maximum_iterations must be a positive integer")
        if (
            isinstance(self.function_tolerance, bool)
            or not math.isfinite(self.function_tolerance)
            or self.function_tolerance <= 0
        ):
            raise ValueError("function_tolerance must be finite and positive")
        if (
            isinstance(self.constraint_tolerance, bool)
            or not math.isfinite(self.constraint_tolerance)
            or self.constraint_tolerance <= 0
        ):
            raise ValueError("constraint_tolerance must be finite and positive")
        if (
            not isinstance(self.maximum_active_set_combinations, int)
            or isinstance(self.maximum_active_set_combinations, bool)
            or self.maximum_active_set_combinations <= 0
        ):
            raise ValueError("maximum_active_set_combinations must be a positive integer")


@dataclass(frozen=True, slots=True)
class SolverResult:
    status: SolverStatus
    weights: tuple[float, ...]
    objective_value: float | None
    iterations: int
    message: str
    gradient_norm: float | None
    maximum_constraint_violation: float
    raw_status_code: int
    solver_identity: str


class ScipySLSQPSolver:
    """Small solver adapter; portfolio constraints and validation live outside it."""

    def __init__(self, configuration: SolverConfiguration | None = None) -> None:
        self.configuration = configuration or SolverConfiguration()

    def solve(
        self,
        objective: Callable[[NDArray[np.float64]], float],
        initial_weights: tuple[float, ...],
        bounds: tuple[tuple[float | None, float | None], ...],
        constraints: tuple[dict[str, Any], ...] = (),
    ) -> SolverResult:
        if not initial_weights or len(initial_weights) != len(bounds):
            return self._failure(
                SolverStatus.INVALID_INPUT,
                "initial weights and bounds must have the same nonzero dimension",
            )
        if any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            for value in initial_weights
        ):
            return self._failure(SolverStatus.INVALID_INPUT, "initial weights must be finite")
        for lower, upper in bounds:
            if lower is not None and not math.isfinite(lower):
                return self._failure(SolverStatus.INVALID_INPUT, "lower bound must be finite")
            if upper is not None and not math.isfinite(upper):
                return self._failure(SolverStatus.INVALID_INPUT, "upper bound must be finite")
            if lower is not None and upper is not None and lower > upper:
                return self._failure(SolverStatus.INFEASIBLE, "solver bounds are contradictory")

        initial = np.asarray(initial_weights, dtype=np.float64)
        try:
            result = minimize(
                objective,
                initial,
                method="SLSQP",
                bounds=bounds,
                constraints=constraints,
                options={
                    "maxiter": self.configuration.maximum_iterations,
                    "ftol": self.configuration.function_tolerance,
                    "disp": False,
                },
            )
            vector = np.asarray(result.x, dtype=np.float64)
            if vector.shape != initial.shape or not np.isfinite(vector).all():
                return self._failure(
                    SolverStatus.NUMERICAL_FAILURE,
                    "solver returned invalid or non-finite weights",
                    raw_status_code=int(result.status),
                    iterations=int(getattr(result, "nit", 0)),
                )
            objective_value = float(result.fun)
            if not math.isfinite(objective_value):
                return self._failure(
                    SolverStatus.NUMERICAL_FAILURE,
                    "solver returned a non-finite objective value",
                    raw_status_code=int(result.status),
                    iterations=int(getattr(result, "nit", 0)),
                )
            violation = max(
                self._constraint_violation(constraints, vector),
                self._bound_violation(bounds, vector),
            )
            jacobian = getattr(result, "jac", None)
            gradient_norm = (
                float(np.linalg.norm(np.asarray(jacobian, dtype=np.float64)))
                if jacobian is not None and np.isfinite(jacobian).all()
                else None
            )
            if bool(result.success):
                status = (
                    SolverStatus.OPTIMAL
                    if violation <= self.configuration.constraint_tolerance
                    else SolverStatus.SOLVER_FAILURE
                )
            elif int(result.status) == 9:
                status = SolverStatus.ITERATION_LIMIT
            elif int(result.status) == 4:
                status = SolverStatus.INFEASIBLE
            elif int(result.status) in (5, 6, 7, 8):
                status = SolverStatus.NUMERICAL_FAILURE
            else:
                status = SolverStatus.SOLVER_FAILURE
            return SolverResult(
                status,
                tuple(float(value) for value in vector),
                objective_value,
                int(getattr(result, "nit", 0)),
                str(result.message),
                gradient_norm,
                violation,
                int(result.status),
                f"scipy.optimize.SLSQP/{scipy.__version__}",
            )
        except (FloatingPointError, np.linalg.LinAlgError, OverflowError) as exc:
            return self._failure(SolverStatus.NUMERICAL_FAILURE, str(exc))
        except (TypeError, ValueError) as exc:
            return self._failure(SolverStatus.SOLVER_FAILURE, str(exc))

    @staticmethod
    def _bound_violation(
        bounds: tuple[tuple[float | None, float | None], ...],
        weights: NDArray[np.float64],
    ) -> float:
        maximum = 0.0
        for value, (lower, upper) in zip(weights, bounds, strict=True):
            if lower is not None:
                maximum = max(maximum, lower - float(value))
            if upper is not None:
                maximum = max(maximum, float(value) - upper)
        return max(maximum, 0.0)

    def _constraint_violation(
        self,
        constraints: tuple[dict[str, Any], ...],
        weights: NDArray[np.float64],
    ) -> float:
        maximum = 0.0
        for constraint in constraints:
            function = constraint.get("fun")
            if not callable(function):
                return float("inf")
            value = np.asarray(function(weights), dtype=np.float64)
            if not np.isfinite(value).all():
                return float("inf")
            if constraint.get("type") == "eq":
                violation = float(np.max(np.abs(value)))
            else:
                violation = max(0.0, -float(np.min(value)))
            maximum = max(maximum, violation)
        return maximum

    @staticmethod
    def _failure(
        status: SolverStatus,
        message: str,
        *,
        raw_status_code: int = -1,
        iterations: int = 0,
    ) -> SolverResult:
        return SolverResult(
            status,
            (),
            None,
            iterations,
            message,
            None,
            float("inf"),
            raw_status_code,
            f"scipy.optimize.SLSQP/{scipy.__version__}",
        )
