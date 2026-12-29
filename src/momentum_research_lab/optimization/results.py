"""Immutable optimization results and structured failure outcomes."""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from hashlib import sha256

from momentum_research_lab.domain.primitives import Money, TimestampNs
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.optimization.constraints import (
    AllocationWeight,
    ConstraintEvaluationReport,
    ConstraintOutcome,
    TransitionCostEstimate,
)
from momentum_research_lab.optimization.covariance import CovarianceEstimate
from momentum_research_lab.optimization.risk import PortfolioRiskMetrics
from momentum_research_lab.optimization.solver import SolverResult, SolverStatus


class OptimizationFailureCode(StrEnum):
    INVALID_INPUT = "INVALID_INPUT"
    MISSING_ALPHA = "MISSING_ALPHA"
    COVARIANCE_FAILURE = "COVARIANCE_FAILURE"
    COST_ESTIMATION_FAILURE = "COST_ESTIMATION_FAILURE"
    INFEASIBLE = "INFEASIBLE"
    ACTIVE_SET_LIMIT = "ACTIVE_SET_LIMIT"
    ITERATION_LIMIT = "ITERATION_LIMIT"
    NUMERICAL_FAILURE = "NUMERICAL_FAILURE"
    SOLVER_FAILURE = "SOLVER_FAILURE"
    POST_SOLVER_VALIDATION_FAILURE = "POST_SOLVER_VALIDATION_FAILURE"


@dataclass(frozen=True, slots=True)
class OptimizationFailure:
    code: OptimizationFailureCode
    diagnostic: str
    input_snapshot_id: str
    decision_timestamp: TimestampNs
    solver_result: SolverResult | None = None
    constraint_report: ConstraintEvaluationReport | None = None

    def __post_init__(self) -> None:
        if not self.diagnostic.strip():
            raise ValueError("optimization failure requires a diagnostic")
        if len(self.input_snapshot_id) != 64 or any(
            char not in "0123456789abcdef" for char in self.input_snapshot_id
        ):
            raise ValueError("optimization failure requires a SHA-256 input snapshot ID")


@dataclass(frozen=True, slots=True)
class OptimizationNoAllocation:
    input_snapshot_id: str
    decision_timestamp: TimestampNs
    portfolio_id: str
    target_weights: tuple[AllocationWeight, ...]
    reason: str
    outcome: ConstraintOutcome = ConstraintOutcome.NO_ALLOCATION

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError("no-allocation outcome requires an explicit reason")
        if any(weight.weight != 0 for weight in self.target_weights):
            raise ValueError("no-allocation outcome cannot contain nonzero target weights")
        instrument_ids = tuple(item.instrument_id for item in self.target_weights)
        if instrument_ids != tuple(sorted(set(instrument_ids), key=str)):
            raise ValueError("no-allocation target weights must be unique and ordered")
        if not self.portfolio_id.strip():
            raise ValueError("no-allocation portfolio ID must be nonempty")
        if self.outcome is not ConstraintOutcome.NO_ALLOCATION:
            raise ValueError("no-allocation outcome must preserve its explicit state")
        if len(self.input_snapshot_id) != 64 or any(
            char not in "0123456789abcdef" for char in self.input_snapshot_id
        ):
            raise ValueError("no-allocation outcome requires a SHA-256 input snapshot ID")


@dataclass(frozen=True, slots=True)
class CovarianceMetadata:
    instrument_ids: tuple[str, ...]
    configuration_hash: str
    lineage_digest: str
    window_start: TimestampNs
    window_end: TimestampNs
    observation_count: int
    return_convention: str
    frequency: str
    regularization: str
    regularization_parameter: float
    condition_number: float | None
    condition_number_is_infinite: bool
    minimum_eigenvalue: float
    maximum_eigenvalue: float

    def __post_init__(self) -> None:
        if self.instrument_ids != tuple(sorted(set(self.instrument_ids))):
            raise ValueError("covariance metadata instrument IDs must be unique and ordered")
        for digest in (self.configuration_hash, self.lineage_digest):
            if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
                raise ValueError("covariance metadata digests must be lowercase SHA-256")
        if self.observation_count < 2:
            raise ValueError("covariance metadata requires at least two observations")
        if not math.isfinite(self.regularization_parameter) or self.regularization_parameter < 0:
            raise ValueError("covariance regularization metadata must be finite and nonnegative")
        if self.condition_number is not None and (
            not math.isfinite(self.condition_number) or self.condition_number < 0
        ):
            raise ValueError("finite covariance condition number must be nonnegative")
        if self.condition_number_is_infinite and self.condition_number is not None:
            raise ValueError("infinite covariance condition number cannot also be finite")
        if not math.isfinite(self.minimum_eigenvalue) or not math.isfinite(
            self.maximum_eigenvalue
        ):
            raise ValueError("covariance eigenvalue metadata must be finite")

    @classmethod
    def from_estimate(cls, estimate: CovarianceEstimate) -> CovarianceMetadata:
        condition = estimate.diagnostics.condition_number
        return cls(
            tuple(str(item) for item in estimate.instrument_ids),
            estimate.configuration_hash,
            estimate.lineage_digest,
            estimate.window_start,
            estimate.window_end,
            estimate.observation_count,
            estimate.return_convention.value,
            estimate.frequency.value,
            estimate.regularization.value,
            estimate.regularization_parameter,
            condition if math.isfinite(condition) else None,
            not math.isfinite(condition),
            estimate.diagnostics.final_minimum_eigenvalue,
            estimate.diagnostics.maximum_eigenvalue,
        )


@dataclass(frozen=True, slots=True)
class OptimizationResult:
    optimization_id: str
    input_snapshot_id: str
    decision_timestamp: TimestampNs
    portfolio_id: str
    target_weights: tuple[AllocationWeight, ...]
    current_weights: tuple[AllocationWeight, ...]
    expected_return_per_period: float
    estimated_portfolio_variance: float
    estimated_portfolio_volatility: float
    annualized_volatility: float | None
    estimated_transition_cost: TransitionCostEstimate
    turnover: Decimal
    solver_result: SolverResult
    constraint_report: ConstraintEvaluationReport
    covariance_metadata: CovarianceMetadata
    risk_metrics: PortfolioRiskMetrics
    alpha_estimate_ids: tuple[str, ...]
    reproducibility_metadata: tuple[tuple[str, str], ...]
    objective_value: float

    def __post_init__(self) -> None:
        for digest in (self.optimization_id, self.input_snapshot_id):
            if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
                raise ValueError("optimization IDs must be lowercase SHA-256")
        if self.solver_result.status not in (
            SolverStatus.OPTIMAL,
            SolverStatus.ACCEPTABLE_CONVERGED,
        ):
            raise ValueError("final optimization result requires an acceptable solver status")
        if self.constraint_report.outcome is not ConstraintOutcome.SATISFIED:
            raise ValueError("final optimization result requires satisfied constraints")
        if not self.portfolio_id.strip():
            raise ValueError("optimization result portfolio ID must be nonempty")
        for weights in (self.target_weights, self.current_weights):
            instrument_ids = tuple(item.instrument_id for item in weights)
            if instrument_ids != tuple(sorted(set(instrument_ids), key=str)):
                raise ValueError("optimization result weights must be unique and ordered")
        numeric_values = (
            self.expected_return_per_period,
            self.estimated_portfolio_variance,
            self.estimated_portfolio_volatility,
            self.objective_value,
        )
        if any(not math.isfinite(value) for value in numeric_values):
            raise ValueError("optimization result metrics must be finite")
        if self.estimated_portfolio_variance < 0 or self.estimated_portfolio_volatility < 0:
            raise ValueError("portfolio variance and volatility must be nonnegative")
        if self.annualized_volatility is not None and (
            not math.isfinite(self.annualized_volatility) or self.annualized_volatility < 0
        ):
            raise ValueError("annualized volatility must be finite and nonnegative")
        if not math.isclose(
            self.estimated_portfolio_variance,
            self.risk_metrics.variance,
            rel_tol=1e-12,
            abs_tol=1e-15,
        ):
            raise ValueError("optimization variance does not reconcile with risk metrics")
        if not math.isclose(
            self.estimated_portfolio_volatility,
            self.risk_metrics.volatility,
            rel_tol=1e-12,
            abs_tol=1e-15,
        ):
            raise ValueError("optimization volatility does not reconcile with risk metrics")
        if self.annualized_volatility != self.risk_metrics.annualized_volatility:
            raise ValueError("annualized volatility does not reconcile with risk metrics")
        if not self.turnover.is_finite() or self.turnover < 0:
            raise ValueError("portfolio turnover must be finite and nonnegative")
        if self.alpha_estimate_ids != tuple(sorted(set(self.alpha_estimate_ids))):
            raise ValueError("alpha estimate IDs must be unique and ordered")
        if any(
            len(reference) != 64 or any(char not in "0123456789abcdef" for char in reference)
            for reference in self.alpha_estimate_ids
        ):
            raise ValueError("alpha estimate references must be lowercase SHA-256")
        if self.reproducibility_metadata != tuple(sorted(set(self.reproducibility_metadata))):
            raise ValueError("reproducibility metadata must be unique and ordered")
        if self.optimization_id != self._calculate_id():
            raise ValueError("optimization ID does not match immutable result content")

    @classmethod
    def create(
        cls,
        *,
        input_snapshot_id: str,
        decision_timestamp: TimestampNs,
        portfolio_id: str,
        target_weights: tuple[AllocationWeight, ...],
        current_weights: tuple[AllocationWeight, ...],
        expected_return_per_period: float,
        estimated_portfolio_variance: float,
        estimated_portfolio_volatility: float,
        annualized_volatility: float | None,
        estimated_transition_cost: TransitionCostEstimate,
        turnover: Decimal,
        solver_result: SolverResult,
        constraint_report: ConstraintEvaluationReport,
        covariance_metadata: CovarianceMetadata,
        risk_metrics: PortfolioRiskMetrics,
        alpha_estimate_ids: tuple[str, ...],
        reproducibility_metadata: tuple[tuple[str, str], ...],
        objective_value: float,
    ) -> OptimizationResult:
        ordered_target = tuple(sorted(target_weights, key=lambda item: str(item.instrument_id)))
        ordered_current = tuple(sorted(current_weights, key=lambda item: str(item.instrument_id)))
        payload = cls._content_payload(
            input_snapshot_id,
            decision_timestamp,
            portfolio_id,
            ordered_target,
            ordered_current,
            expected_return_per_period,
            estimated_portfolio_variance,
            estimated_portfolio_volatility,
            annualized_volatility,
            estimated_transition_cost,
            turnover,
            solver_result,
            constraint_report,
            covariance_metadata,
            risk_metrics,
            tuple(sorted(set(alpha_estimate_ids))),
            tuple(sorted(reproducibility_metadata)),
            objective_value,
        )
        return cls(
            sha256(canonical_json_bytes(payload)).hexdigest(),
            input_snapshot_id,
            decision_timestamp,
            portfolio_id,
            ordered_target,
            ordered_current,
            expected_return_per_period,
            estimated_portfolio_variance,
            estimated_portfolio_volatility,
            annualized_volatility,
            estimated_transition_cost,
            turnover,
            solver_result,
            constraint_report,
            covariance_metadata,
            risk_metrics,
            tuple(sorted(set(alpha_estimate_ids))),
            tuple(sorted(reproducibility_metadata)),
            objective_value,
        )

    def _calculate_id(self) -> str:
        return sha256(
            canonical_json_bytes(
                self._content_payload(
                    self.input_snapshot_id,
                    self.decision_timestamp,
                    self.portfolio_id,
                    self.target_weights,
                    self.current_weights,
                    self.expected_return_per_period,
                    self.estimated_portfolio_variance,
                    self.estimated_portfolio_volatility,
                    self.annualized_volatility,
                    self.estimated_transition_cost,
                    self.turnover,
                    self.solver_result,
                    self.constraint_report,
                    self.covariance_metadata,
                    self.risk_metrics,
                    self.alpha_estimate_ids,
                    self.reproducibility_metadata,
                    self.objective_value,
                )
            )
        ).hexdigest()

    @staticmethod
    def _content_payload(
        input_snapshot_id: str,
        decision_timestamp: TimestampNs,
        portfolio_id: str,
        target_weights: tuple[AllocationWeight, ...],
        current_weights: tuple[AllocationWeight, ...],
        expected_return_per_period: float,
        estimated_portfolio_variance: float,
        estimated_portfolio_volatility: float,
        annualized_volatility: float | None,
        estimated_transition_cost: TransitionCostEstimate,
        turnover: Decimal,
        solver_result: SolverResult,
        constraint_report: ConstraintEvaluationReport,
        covariance_metadata: CovarianceMetadata,
        risk_metrics: PortfolioRiskMetrics,
        alpha_estimate_ids: tuple[str, ...],
        reproducibility_metadata: tuple[tuple[str, str], ...],
        objective_value: float,
    ) -> dict[str, object]:
        return {
            "input_snapshot_id": input_snapshot_id,
            "decision_timestamp": decision_timestamp,
            "portfolio_id": portfolio_id,
            "target_weights": target_weights,
            "current_weights": current_weights,
            "expected_return_per_period": expected_return_per_period,
            "estimated_portfolio_variance": estimated_portfolio_variance,
            "estimated_portfolio_volatility": estimated_portfolio_volatility,
            "annualized_volatility": annualized_volatility,
            "estimated_transition_cost": estimated_transition_cost,
            "turnover": turnover,
            "solver_result": solver_result,
            "constraint_report": constraint_report,
            "covariance_metadata": covariance_metadata,
            "risk_metrics": risk_metrics,
            "alpha_estimate_ids": alpha_estimate_ids,
            "reproducibility_metadata": reproducibility_metadata,
            "objective_value": objective_value,
        }
