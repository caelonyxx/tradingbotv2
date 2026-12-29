"""Cost-aware constrained mean-variance optimization orchestration."""

from __future__ import annotations

import math
import platform
from decimal import Decimal
from hashlib import sha256
from collections.abc import Callable
from itertools import combinations
from math import comb
from typing import Any

import numpy as np
import scipy
from numpy.typing import NDArray

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.optimization.alpha import (
    AlphaEstimate,
    AlphaInputError,
    AlphaInputFailureCode,
    validate_alpha_estimates,
)
from momentum_research_lab.optimization.constraints import (
    AllocationWeight,
    ConstraintCategory,
    ConstraintEvaluationInput,
    ConstraintEvaluationReport,
    ConstraintOutcome,
    ConstraintRule,
    ConstraintSeverity,
    LiquidityCapacity,
    PortfolioConstraintEvaluator,
    TransitionCostEstimate,
    TurnoverConvention,
)
from momentum_research_lab.optimization.covariance import CovarianceEstimate
from momentum_research_lab.optimization.problem import OptimizationProblem
from momentum_research_lab.optimization.results import (
    CovarianceMetadata,
    OptimizationFailure,
    OptimizationFailureCode,
    OptimizationNoAllocation,
    OptimizationResult,
)
from momentum_research_lab.optimization.risk import portfolio_risk_metrics, portfolio_variance
from momentum_research_lab.optimization.solver import (
    ScipySLSQPSolver,
    SolverResult,
    SolverStatus,
)


class OptimizationEngine:
    """Builds, solves and independently post-validates a Stage 7.2 allocation proposal."""

    def optimize(
        self,
        problem: OptimizationProblem,
    ) -> OptimizationResult | OptimizationFailure | OptimizationNoAllocation:
        eligible_ids = problem.eligible_long_instrument_ids
        full_ids = self._full_instrument_universe(problem)
        if not eligible_ids:
            return OptimizationNoAllocation(
                problem.input_snapshot_id,
                problem.decision_timestamp,
                problem.portfolio_state.portfolio_id,
                tuple(AllocationWeight(instrument_id, Decimal(0)) for instrument_id in full_ids),
                "No valid LONG instruments remain after Stage 5 eligibility validation.",
            )
        covariance = problem.covariance_estimate
        if covariance is None or covariance.instrument_ids != eligible_ids:
            return self._failure(
                problem,
                OptimizationFailureCode.COVARIANCE_FAILURE,
                "covariance matrix must exactly match the eligible LONG instrument universe",
            )
        try:
            alpha = validate_alpha_estimates(
                eligible_ids,
                problem.alpha_estimates,
                decision_timestamp=problem.decision_timestamp,
                return_convention=covariance.return_convention,
                frequency=covariance.frequency,
            )
        except AlphaInputError as exc:
            code = (
                OptimizationFailureCode.MISSING_ALPHA
                if exc.code is AlphaInputFailureCode.MISSING_FORECAST
                else OptimizationFailureCode.INVALID_INPUT
            )
            return self._failure(problem, code, exc.diagnostic)
        if not covariance.diagnostics.positive_semidefinite:
            return self._failure(
                problem,
                OptimizationFailureCode.COVARIANCE_FAILURE,
                "non-positive-semidefinite covariance matrix cannot enter optimization",
            )

        evaluator = PortfolioConstraintEvaluator(problem.constraint_configuration)
        preflight = evaluator.preflight(problem.eligibility, problem.decision_timestamp)
        if not preflight.feasible:
            return self._failure(
                problem,
                OptimizationFailureCode.INFEASIBLE,
                "; ".join(issue.diagnostic for issue in preflight.issues),
            )

        capacity_by_id = {
            item.instrument_id: item for item in problem.liquidity_capacities
        }
        for rule in problem.constraint_configuration.rules:
            if rule.enabled and rule.category is ConstraintCategory.LIQUIDITY:
                missing = tuple(
                    instrument_id
                    for instrument_id in rule.scope
                    if instrument_id not in capacity_by_id
                )
                if missing:
                    return self._failure(
                        problem,
                        OptimizationFailureCode.INVALID_INPUT,
                        f"liquidity capacity is missing for instruments: {missing}",
                    )

        expected_values: list[float] = []
        for item in alpha:
            if item.expected_return_per_period is None:
                return self._failure(
                    problem,
                    OptimizationFailureCode.MISSING_ALPHA,
                    "valid alpha forecast is missing its expected-return value",
                )
            expected_values.append(item.expected_return_per_period)
        alpha_values = np.asarray(expected_values, dtype=np.float64)
        covariance_matrix = np.asarray(covariance.covariance_matrix, dtype=np.float64)
        if not np.isfinite(alpha_values).all() or not np.isfinite(covariance_matrix).all():
            return self._failure(
                problem,
                OptimizationFailureCode.INVALID_INPUT,
                "alpha and covariance inputs must be finite",
            )

        current_weights = problem.portfolio_state.current_weights
        current_by_id = {
            item.instrument_id: item.weight for item in current_weights
        }
        full_target_ids = full_ids
        instrument_index = {
            instrument_id: index for index, instrument_id in enumerate(eligible_ids)
        }
        hard_rules = tuple(
            rule
            for rule in problem.constraint_configuration.rules
            if rule.enabled and rule.severity in (ConstraintSeverity.HARD, ConstraintSeverity.FATAL)
        )
        long_only = any(rule.category is ConstraintCategory.LONG_ONLY for rule in hard_rules)
        base_bounds = self._instrument_bounds(eligible_ids, hard_rules, long_only)
        if any(
            lower is not None and upper is not None and lower > upper
            for lower, upper in base_bounds
        ):
            return self._failure(
                problem,
                OptimizationFailureCode.INFEASIBLE,
                "instrument allocation bounds are contradictory",
            )

        minimum_positions = max(
            (
                math.ceil(rule.threshold)
                for rule in hard_rules
                if rule.category is ConstraintCategory.MIN_POSITIONS
                and rule.threshold is not None
            ),
            default=0,
        )
        required_active = {
            instrument_index[rule.scope[0]]
            for rule in hard_rules
            if rule.category is ConstraintCategory.INSTRUMENT_WEIGHT
            and rule.scope[0] in instrument_index
            and rule.minimum is not None
            and rule.minimum > 0
        }
        active_sets = self._active_sets(
            len(eligible_ids),
            minimum_positions,
            required_active,
            problem.solver_configuration.maximum_active_set_combinations,
        )
        if active_sets is None:
            return self._failure(
                problem,
                OptimizationFailureCode.ACTIVE_SET_LIMIT,
                "minimum-position active-set search exceeds configured combination limit",
            )
        if not active_sets:
            return self._failure(
                problem,
                OptimizationFailureCode.INFEASIBLE,
                "minimum-position requirements cannot be satisfied by eligible instruments",
            )

        candidate_cache: dict[
            tuple[float, ...],
            tuple[tuple[AllocationWeight, ...], TransitionCostEstimate],
        ] = {}
        cost_errors: list[str] = []

        def candidate_state(
            values: NDArray[np.float64],
        ) -> tuple[tuple[AllocationWeight, ...], TransitionCostEstimate]:
            key = tuple(float(value) for value in values)
            cached = candidate_cache.get(key)
            if cached is not None:
                return cached
            if len(key) != len(eligible_ids) or not all(math.isfinite(value) for value in key):
                raise ValueError("candidate allocation vector is invalid")
            target_by_id = {
                instrument_id: Decimal(str(weight))
                for instrument_id, weight in zip(eligible_ids, key, strict=True)
            }
            full_target = tuple(
                AllocationWeight(instrument_id, target_by_id.get(instrument_id, Decimal(0)))
                for instrument_id in full_target_ids
            )
            try:
                cost = problem.cost_model.estimate(
                    full_target,
                    current_weights,
                    problem.portfolio_state.nav,
                    decision_timestamp=problem.decision_timestamp,
                )
            except (ArithmeticError, TypeError, ValueError) as exc:
                cost_errors.append(str(exc))
                raise ValueError(f"candidate transition-cost estimation failed: {exc}") from exc
            cached = (full_target, cost)
            candidate_cache[key] = cached
            return cached

        def objective(values: NDArray[np.float64]) -> float:
            expected_return = float(alpha_values @ values)
            variance = portfolio_variance(tuple(float(value) for value in values), covariance)
            _, cost = candidate_state(values)
            cost_ratio = float(cost.amount.amount / problem.portfolio_state.nav.amount)
            utility = (
                expected_return
                - (problem.risk_aversion / 2.0) * variance
                - cost_ratio
            )
            if not math.isfinite(utility):
                raise ValueError("mean-variance objective produced a non-finite value")
            return -utility

        solver = ScipySLSQPSolver(problem.solver_configuration)
        solver_results: list[SolverResult] = []
        valid_candidates: list[
            tuple[
                float,
                SolverResult,
                tuple[AllocationWeight, ...],
                TransitionCostEstimate,
                ConstraintEvaluationReport,
            ]
        ] = []
        latest_report: ConstraintEvaluationReport | None = None

        for active_set in active_sets:
            bounds = tuple(
                (0.0, 0.0) if index not in active_set else base_bounds[index]
                for index in range(len(eligible_ids))
            )
            initial = self._initial_weights(
                eligible_ids,
                alpha,
                current_by_id,
                bounds,
                hard_rules,
                long_only,
            )
            solver_constraints = self._solver_constraints(
                problem,
                hard_rules,
                instrument_index,
                full_target_ids,
                current_by_id,
                capacity_by_id,
                candidate_state,
                long_only,
            )
            solver_result = solver.solve(objective, initial, bounds, solver_constraints)
            solver_results.append(solver_result)
            if cost_errors:
                return self._failure(
                    problem,
                    OptimizationFailureCode.COST_ESTIMATION_FAILURE,
                    cost_errors[0],
                    solver_result=solver_result,
                )
            if solver_result.status not in (
                SolverStatus.OPTIMAL,
                SolverStatus.ACCEPTABLE_CONVERGED,
            ):
                continue
            if (
                minimum_positions
                and sum(value != 0.0 for value in solver_result.weights) < minimum_positions
            ):
                continue
            vector = np.asarray(solver_result.weights, dtype=np.float64)
            try:
                full_target, cost = candidate_state(vector)
            except ValueError as exc:
                return self._failure(
                    problem,
                    OptimizationFailureCode.COST_ESTIMATION_FAILURE,
                    str(exc),
                    solver_result=solver_result,
                )
            evaluation_input = ConstraintEvaluationInput(
                problem.decision_timestamp,
                problem.input_snapshot_id,
                full_target,
                current_weights,
                problem.eligibility,
                problem.portfolio_state.nav,
                problem.portfolio_state.available_cash,
                problem.liquidity_capacities,
                cost,
            )
            report = evaluator.evaluate(evaluation_input)
            latest_report = report
            if report.outcome is not ConstraintOutcome.SATISFIED:
                continue
            expected_return = float(alpha_values @ vector)
            risk_metrics = portfolio_risk_metrics(solver_result.weights, covariance)
            cost_ratio = float(cost.amount.amount / problem.portfolio_state.nav.amount)
            variance = risk_metrics.variance
            objective_value = (
                expected_return
                - (problem.risk_aversion / 2.0) * variance
                - cost_ratio
            )
            valid_candidates.append(
                (objective_value, solver_result, full_target, cost, report)
            )

        if not valid_candidates:
            if cost_errors:
                return self._failure(
                    problem,
                    OptimizationFailureCode.COST_ESTIMATION_FAILURE,
                    cost_errors[0],
                    solver_result=solver_results[-1] if solver_results else None,
                    constraint_report=latest_report,
                )
            if any(item.status is SolverStatus.ITERATION_LIMIT for item in solver_results):
                return self._failure(
                    problem,
                    OptimizationFailureCode.ITERATION_LIMIT,
                    "solver reached its configured iteration limit",
                    solver_result=solver_results[-1],
                    constraint_report=latest_report,
                )
            if any(item.status is SolverStatus.NUMERICAL_FAILURE for item in solver_results):
                return self._failure(
                    problem,
                    OptimizationFailureCode.NUMERICAL_FAILURE,
                    "solver encountered a numerical failure",
                    solver_result=solver_results[-1],
                    constraint_report=latest_report,
                )
            if any(item.status is SolverStatus.SOLVER_FAILURE for item in solver_results):
                return self._failure(
                    problem,
                    OptimizationFailureCode.SOLVER_FAILURE,
                    "numerical solver did not produce an acceptable convergence result",
                    solver_result=solver_results[-1],
                    constraint_report=latest_report,
                )
            if any(item.status is SolverStatus.INVALID_INPUT for item in solver_results):
                return self._failure(
                    problem,
                    OptimizationFailureCode.INVALID_INPUT,
                    "solver rejected its mathematical problem inputs",
                    solver_result=solver_results[-1],
                    constraint_report=latest_report,
                )
            if any(item.status is SolverStatus.INFEASIBLE for item in solver_results):
                return self._failure(
                    problem,
                    OptimizationFailureCode.INFEASIBLE,
                    "solver could not find a feasible allocation",
                    solver_result=solver_results[-1],
                    constraint_report=latest_report,
                )
            return self._failure(
                problem,
                OptimizationFailureCode.POST_SOLVER_VALIDATION_FAILURE,
                "no solver candidate passed independent Stage 7.1 constraint validation",
                solver_result=solver_results[-1] if solver_results else None,
                constraint_report=latest_report,
            )

        objective_value, best_solver, target_weights, transition_cost, constraint_report = max(
            valid_candidates, key=lambda item: item[0]
        )
        risk_metrics = portfolio_risk_metrics(best_solver.weights, covariance)
        expected_return = float(alpha_values @ np.asarray(best_solver.weights, dtype=np.float64))
        reproducibility = self._reproducibility_metadata(
            problem, alpha, best_solver, covariance
        )
        return OptimizationResult.create(
            input_snapshot_id=problem.input_snapshot_id,
            decision_timestamp=problem.decision_timestamp,
            portfolio_id=problem.portfolio_state.portfolio_id,
            target_weights=target_weights,
            current_weights=current_weights,
            expected_return_per_period=expected_return,
            estimated_portfolio_variance=risk_metrics.variance,
            estimated_portfolio_volatility=risk_metrics.volatility,
            annualized_volatility=risk_metrics.annualized_volatility,
            estimated_transition_cost=transition_cost,
            turnover=constraint_report.turnover,
            solver_result=best_solver,
            constraint_report=constraint_report,
            covariance_metadata=CovarianceMetadata.from_estimate(covariance),
            risk_metrics=risk_metrics,
            alpha_estimate_ids=tuple(item.alpha_estimate_id for item in alpha),
            reproducibility_metadata=reproducibility,
            objective_value=objective_value,
        )

    @staticmethod
    def _failure(
        problem: OptimizationProblem,
        code: OptimizationFailureCode,
        diagnostic: str,
        *,
        solver_result: SolverResult | None = None,
        constraint_report: ConstraintEvaluationReport | None = None,
    ) -> OptimizationFailure:
        return OptimizationFailure(
            code,
            diagnostic,
            problem.input_snapshot_id,
            problem.decision_timestamp,
            solver_result,
            constraint_report,
        )

    @staticmethod
    def _full_instrument_universe(problem: OptimizationProblem) -> tuple[InstrumentId, ...]:
        instrument_ids = {item.instrument_id for item in problem.eligibility}
        instrument_ids.update(
            item.instrument_id for item in problem.portfolio_state.current_weights
        )
        instrument_ids.update(
            instrument_id
            for rule in problem.constraint_configuration.rules
            for instrument_id in rule.scope
        )
        return tuple(sorted(instrument_ids, key=str))

    @staticmethod
    def _active_sets(
        instrument_count: int,
        minimum_positions: int,
        required_active: set[int],
        maximum_combinations: int,
    ) -> tuple[tuple[int, ...], ...] | None:
        if minimum_positions <= 0:
            return (tuple(range(instrument_count)),)
        if minimum_positions > instrument_count or len(required_active) > instrument_count:
            return ()
        optional = tuple(index for index in range(instrument_count) if index not in required_active)
        minimum_optional = max(0, minimum_positions - len(required_active))
        total = sum(
            comb(len(optional), count)
            for count in range(minimum_optional, len(optional) + 1)
        )
        if total > maximum_combinations:
            return None
        active_sets: list[tuple[int, ...]] = []
        for count in range(minimum_optional, len(optional) + 1):
            for selected in combinations(optional, count):
                active_sets.append(tuple(sorted(required_active | set(selected))))
        return tuple(active_sets)

    @staticmethod
    def _instrument_bounds(
        instrument_ids: tuple[InstrumentId, ...],
        rules: tuple[ConstraintRule, ...],
        long_only: bool,
    ) -> tuple[tuple[float | None, float | None], ...]:
        bounds: list[tuple[float | None, float | None]] = []
        for instrument_id in instrument_ids:
            lower: float | None = 0.0 if long_only else None
            upper: float | None = None
            for rule in rules:
                if (
                    rule.category is ConstraintCategory.INSTRUMENT_WEIGHT
                    and rule.scope[0] == instrument_id
                    and long_only
                ):
                    if rule.minimum is not None:
                        lower = max(lower or 0.0, float(rule.minimum))
                    if rule.maximum is not None:
                        upper = float(rule.maximum) if upper is None else min(
                            upper, float(rule.maximum)
                        )
            bounds.append((lower, upper))
        return tuple(bounds)

    @staticmethod
    def _initial_weights(
        instrument_ids: tuple[InstrumentId, ...],
        alpha: tuple[AlphaEstimate, ...],
        current_weights: dict[InstrumentId, Decimal],
        bounds: tuple[tuple[float | None, float | None], ...],
        rules: tuple[ConstraintRule, ...],
        long_only: bool,
    ) -> tuple[float, ...]:
        initial: list[float] = []
        for index, instrument_id in enumerate(instrument_ids):
            value = float(current_weights.get(instrument_id, Decimal(0)))
            if long_only:
                value = max(value, 0.0)
            for rule in rules:
                if (
                    rule.category is ConstraintCategory.INSTRUMENT_WEIGHT
                    and rule.scope[0] == instrument_id
                    and rule.minimum is not None
                    and not long_only
                    and abs(value) < float(rule.minimum)
                ):
                    expected = alpha[index].expected_return_per_period
                    if expected is None:
                        raise ValueError("alpha expected-return value is missing")
                    value = float(rule.minimum) if expected >= 0 else -float(rule.minimum)
            lower, upper = bounds[index]
            if lower is not None:
                value = max(value, lower)
            if upper is not None:
                value = min(value, upper)
            initial.append(value)
        return tuple(initial)

    @staticmethod
    def _solver_constraints(
        problem: OptimizationProblem,
        rules: tuple[ConstraintRule, ...],
        instrument_index: dict[InstrumentId, int],
        full_target_ids: tuple[InstrumentId, ...],
        current_by_id: dict[InstrumentId, Decimal],
        capacity_by_id: dict[InstrumentId, LiquidityCapacity],
        candidate_state: Callable[
            [NDArray[np.float64]], tuple[tuple[AllocationWeight, ...], TransitionCostEstimate]
        ],
        long_only: bool,
    ) -> tuple[dict[str, Any], ...]:
        constraints: list[dict[str, Any]] = []
        nav = problem.portfolio_state.nav.amount
        available_cash = problem.portfolio_state.available_cash.amount
        turnover_convention = problem.constraint_configuration.turnover_convention

        def maps(
            values: NDArray[np.float64],
        ) -> tuple[dict[InstrumentId, Decimal], TransitionCostEstimate]:
            target_weights, cost = candidate_state(values)
            return ({item.instrument_id: item.weight for item in target_weights}, cost)

        def turnover(target: dict[InstrumentId, Decimal]) -> Decimal:
            l1 = sum(
                (
                    abs(target.get(instrument_id, Decimal(0)) - current_by_id.get(
                        instrument_id, Decimal(0)
                    ))
                    for instrument_id in full_target_ids
                ),
                Decimal(0),
            )
            return (
                l1 / Decimal(2)
                if turnover_convention is TurnoverConvention.ONE_WAY_HALF_L1
                else l1
            )

        for rule in rules:
            category = rule.category
            if category is ConstraintCategory.INSTRUMENT_WEIGHT:
                if rule.scope[0] not in instrument_index:
                    continue
                if not long_only:
                    index = instrument_index[rule.scope[0]]
                    if rule.minimum is not None:
                        minimum = float(rule.minimum)
                        constraints.append(
                            {
                                "type": "ineq",
                                "fun": lambda values, index=index, minimum=minimum: (
                                    abs(float(values[index])) - minimum
                                ),
                            }
                        )
                    if rule.maximum is not None:
                        maximum = float(rule.maximum)
                        constraints.append(
                            {
                                "type": "ineq",
                                "fun": lambda values, index=index, maximum=maximum: (
                                    maximum - abs(float(values[index]))
                                ),
                            }
                        )
            elif category is ConstraintCategory.LONG_ONLY:
                continue
            elif category is ConstraintCategory.GROSS_EXPOSURE:
                threshold = OptimizationEngine._threshold(rule)
                constraints.append(
                    {
                        "type": "ineq",
                        "fun": lambda values, threshold=threshold: (
                            threshold - float(
                                sum(abs(value) for value in maps(values)[0].values())
                            )
                        ),
                    }
                )
            elif category is ConstraintCategory.NET_EXPOSURE:
                threshold = OptimizationEngine._threshold(rule)
                constraints.append(
                    {
                        "type": "ineq",
                        "fun": lambda values, threshold=threshold: (
                            threshold
                            - abs(float(sum(maps(values)[0].values(), Decimal(0))))
                        ),
                    }
                )
            elif category is ConstraintCategory.GROUP_EXPOSURE:
                threshold = OptimizationEngine._threshold(rule)
                scope = rule.scope
                constraints.append(
                    {
                        "type": "ineq",
                        "fun": lambda values, threshold=threshold, scope=scope: (
                            threshold
                            - float(
                                sum(
                                    abs(maps(values)[0].get(instrument_id, Decimal(0)))
                                    for instrument_id in scope
                                )
                            )
                        ),
                    }
                )
            elif category is ConstraintCategory.TURNOVER:
                threshold = OptimizationEngine._threshold(rule)
                constraints.append(
                    {
                        "type": "ineq",
                        "fun": lambda values, threshold=threshold: (
                            threshold - float(turnover(maps(values)[0]))
                        ),
                    }
                )
            elif category is ConstraintCategory.TRANSACTION_COST:
                threshold = OptimizationEngine._threshold(rule)
                constraints.append(
                    {
                        "type": "ineq",
                        "fun": lambda values, threshold=threshold: (
                            threshold - float(maps(values)[1].amount.amount)
                        ),
                    }
                )
            elif category is ConstraintCategory.INSTRUMENT_TRANSACTION_COST:
                threshold = OptimizationEngine._threshold(rule)
                instrument_id = rule.scope[0]

                def instrument_cost_residual(
                    values: NDArray[np.float64],
                    threshold: float = threshold,
                    instrument_id: InstrumentId = instrument_id,
                ) -> float:
                    _, cost = maps(values)
                    costs = {
                        item.instrument_id: item.amount.amount
                        for item in cost.instrument_costs
                    }
                    if instrument_id not in costs:
                        raise ValueError(
                            f"instrument transition cost is missing for {instrument_id}"
                        )
                    return threshold - float(costs[instrument_id])

                constraints.append({"type": "ineq", "fun": instrument_cost_residual})
            elif category is ConstraintCategory.LIQUIDITY:
                for instrument_id in rule.scope:
                    capacity = capacity_by_id[instrument_id]
                    effective_limit = min(
                        OptimizationEngine._required_decimal_threshold(rule),
                        capacity.maximum_trade_notional.amount,
                    )

                    def liquidity_residual(
                        values: NDArray[np.float64],
                        instrument_id: InstrumentId = instrument_id,
                        effective_limit: Decimal = effective_limit,
                    ) -> float:
                        target, _ = maps(values)
                        delta = abs(
                            target.get(instrument_id, Decimal(0))
                            - current_by_id.get(instrument_id, Decimal(0))
                        )
                        return float(effective_limit - delta * nav)

                    constraints.append({"type": "ineq", "fun": liquidity_residual})
            elif category is ConstraintCategory.CASH_BALANCE:
                threshold = OptimizationEngine._threshold(rule)
                constraints.append(
                    {
                        "type": "ineq",
                        "fun": lambda values, threshold=threshold: (
                            float(available_cash) - threshold
                        ),
                    }
                )
            elif category is ConstraintCategory.CASH_FEASIBILITY:
                threshold = OptimizationEngine._threshold(rule)

                def cash_residual(
                    values: NDArray[np.float64],
                    threshold: float = threshold,
                ) -> float:
                    target, cost = maps(values)
                    buy = Decimal(0)
                    sell = Decimal(0)
                    for instrument_id in full_target_ids:
                        delta = target.get(instrument_id, Decimal(0)) - current_by_id.get(
                            instrument_id, Decimal(0)
                        )
                        if delta > 0:
                            buy += delta * nav
                        else:
                            sell += -delta * nav
                    return float(available_cash + sell - cost.amount.amount - buy) - threshold

                constraints.append({"type": "ineq", "fun": cash_residual})
            elif category is ConstraintCategory.MIN_POSITIONS:
                continue
            elif category is ConstraintCategory.FULLY_INVESTED:
                threshold = OptimizationEngine._threshold(rule)
                constraints.append(
                    {
                        "type": "eq",
                        "fun": lambda values, threshold=threshold: (
                            float(sum(maps(values)[0].values(), Decimal(0))) - threshold
                        ),
                    }
                )
        return tuple(constraints)

    @staticmethod
    def _threshold(rule: ConstraintRule) -> float:
        if rule.threshold is None:
            raise ValueError(f"constraint {rule.constraint_id} requires a threshold")
        return float(rule.threshold)

    @staticmethod
    def _required_decimal_threshold(rule: ConstraintRule) -> Decimal:
        if rule.threshold is None:
            raise ValueError(f"constraint {rule.constraint_id} requires a threshold")
        return rule.threshold

    @staticmethod
    def _reproducibility_metadata(
        problem: OptimizationProblem,
        alpha: tuple[AlphaEstimate, ...],
        solver_result: SolverResult,
        covariance: CovarianceEstimate,
    ) -> tuple[tuple[str, str], ...]:
        alpha_model = alpha[0]
        constraint_hash = sha256(
            canonical_json_bytes(problem.constraint_configuration)
        ).hexdigest()
        solver_hash = sha256(
            canonical_json_bytes(problem.solver_configuration)
        ).hexdigest()
        return tuple(
            sorted(
                (
                    ("alpha_model_id", alpha_model.model_id),
                    ("alpha_model_version", alpha_model.model_version),
                    ("alpha_configuration_hash", alpha_model.configuration_hash),
                    ("constraint_configuration_hash", constraint_hash),
                    ("constraint_policy_version", problem.constraint_configuration.policy_version),
                    ("covariance_configuration_hash", covariance.configuration_hash),
                    ("cost_model_id", problem.cost_model.model_identity[0]),
                    ("cost_model_version", problem.cost_model.model_identity[1]),
                    ("cost_scenario_id", problem.cost_model.model_identity[2]),
                    ("cost_configuration_hash", problem.cost_model.model_identity[3]),
                    ("numpy_version", np.__version__),
                    ("python_version", platform.python_version()),
                    ("scipy_version", scipy.__version__),
                    ("solver_configuration_hash", solver_hash),
                    ("solver_identity", solver_result.solver_identity),
                )
            )
        )
