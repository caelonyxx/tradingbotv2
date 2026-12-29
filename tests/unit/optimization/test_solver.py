"""Tests for deterministic SLSQP solver status and diagnostics."""

from __future__ import annotations

import math

import pytest

from momentum_research_lab.optimization.solver import (
    ScipySLSQPSolver,
    SolverConfiguration,
    SolverStatus,
)


def test_slsqp_solves_reference_quadratic_with_equality_and_bounds() -> None:
    solver = ScipySLSQPSolver()
    result = solver.solve(
        lambda weights: (weights[0] - 0.3) ** 2 + (weights[1] - 0.7) ** 2,
        (0.5, 0.5),
        ((0.0, 1.0), (0.0, 1.0)),
        ({"type": "eq", "fun": lambda weights: weights[0] + weights[1] - 1.0},),
    )
    assert result.status is SolverStatus.OPTIMAL
    assert result.weights == pytest.approx((0.3, 0.7), abs=1e-7)
    assert result.maximum_constraint_violation <= 1e-8
    assert result.iterations > 0
    assert "SLSQP" in result.solver_identity


def test_slsqp_is_deterministic_for_identical_inputs() -> None:
    solver = ScipySLSQPSolver()

    def objective(weights):
        return (weights[0] - 0.25) ** 2 + (weights[1] - 0.75) ** 2

    def sum_to_one(weights):
        return weights.sum() - 1.0

    constraints = ({"type": "eq", "fun": sum_to_one},)
    first = solver.solve(objective, (0.5, 0.5), ((0.0, 1.0), (0.0, 1.0)), constraints)
    second = solver.solve(objective, (0.5, 0.5), ((0.0, 1.0), (0.0, 1.0)), constraints)
    assert first.status is second.status
    assert first.weights == second.weights
    assert first.objective_value == second.objective_value


def test_solver_rejects_invalid_dimensions_and_contradictory_bounds() -> None:
    solver = ScipySLSQPSolver()
    invalid = solver.solve(lambda weights: float(weights[0] ** 2), (), ())
    assert invalid.status is SolverStatus.INVALID_INPUT
    infeasible = solver.solve(
        lambda weights: float(weights[0] ** 2),
        (0.5,),
        ((1.0, 0.0),),
    )
    assert infeasible.status is SolverStatus.INFEASIBLE


def test_solver_rejects_nonfinite_initial_weights_and_configuration() -> None:
    solver = ScipySLSQPSolver()
    result = solver.solve(
        lambda weights: float(weights[0] ** 2),
        (math.nan,),
        ((0.0, 1.0),),
    )
    assert result.status is SolverStatus.INVALID_INPUT
    with pytest.raises(ValueError, match="positive integer"):
        SolverConfiguration(maximum_iterations=0)
