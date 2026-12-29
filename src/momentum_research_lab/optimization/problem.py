"""Immutable optimization input snapshot and lineage fingerprint."""

from __future__ import annotations

import math
from dataclasses import dataclass
from hashlib import sha256

from momentum_research_lab.domain.enums import SignalDirection
from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.optimization.alpha import AlphaEstimate
from momentum_research_lab.optimization.constraints import (
    ConstraintConfiguration,
    InstrumentEligibility,
    LiquidityCapacity,
)
from momentum_research_lab.optimization.costs import Stage6TransitionCostModel
from momentum_research_lab.optimization.covariance import CovarianceEstimate
from momentum_research_lab.optimization.portfolio_state import PortfolioState
from momentum_research_lab.optimization.solver import SolverConfiguration


@dataclass(frozen=True, slots=True)
class OptimizationProblem:
    input_snapshot_id: str
    decision_timestamp: TimestampNs
    portfolio_state: PortfolioState
    eligibility: tuple[InstrumentEligibility, ...]
    alpha_estimates: tuple[AlphaEstimate, ...]
    covariance_estimate: CovarianceEstimate | None
    constraint_configuration: ConstraintConfiguration
    liquidity_capacities: tuple[LiquidityCapacity, ...]
    cost_model: Stage6TransitionCostModel
    risk_aversion: float
    solver_configuration: SolverConfiguration

    def __post_init__(self) -> None:
        if (
            len(self.input_snapshot_id) != 64
            or any(char not in "0123456789abcdef" for char in self.input_snapshot_id)
        ):
            raise ValueError("optimization input snapshot ID must be lowercase SHA-256")
        if self.decision_timestamp.value != self.portfolio_state.decision_timestamp.value:
            raise ValueError("optimization and portfolio-state timestamps must match")
        if (
            isinstance(self.risk_aversion, bool)
            or not isinstance(self.risk_aversion, (int, float))
            or not math.isfinite(self.risk_aversion)
            or self.risk_aversion <= 0
        ):
            raise ValueError("risk aversion must be finite and positive")
        eligibility_ids = tuple(item.instrument_id for item in self.eligibility)
        if eligibility_ids != tuple(sorted(set(eligibility_ids), key=str)):
            raise ValueError("instrument eligibility must be unique and canonically ordered")
        alpha_ids = tuple(item.instrument_id for item in self.alpha_estimates)
        if alpha_ids != tuple(sorted(set(alpha_ids), key=str)):
            raise ValueError("alpha estimates must be unique and canonically ordered")
        capacity_ids = tuple(item.instrument_id for item in self.liquidity_capacities)
        if capacity_ids != tuple(sorted(set(capacity_ids), key=str)):
            raise ValueError("liquidity capacities must be unique and canonically ordered")
        eligibility_set = set(eligibility_ids)
        current_ids = {item.instrument_id for item in self.portfolio_state.current_weights}
        if not current_ids.issubset(eligibility_set):
            raise ValueError("every current holding requires an explicit eligibility state")
        for rule in self.constraint_configuration.rules:
            if not set(rule.scope).issubset(eligibility_set):
                raise ValueError(
                    f"constraint {rule.constraint_id} references an instrument without eligibility"
                )
        for capacity in self.liquidity_capacities:
            if capacity.instrument_id not in eligibility_set:
                raise ValueError("liquidity capacity references an instrument without eligibility")
            if capacity.maximum_trade_notional.currency != self.portfolio_state.nav.currency:
                raise ValueError("liquidity capacity currency must match portfolio NAV")
            if capacity.observed_at.value > self.decision_timestamp.value:
                raise ValueError("future liquidity capacity cannot enter optimization")
        if self.input_snapshot_id != self._calculate_snapshot_id():
            raise ValueError("optimization input snapshot ID does not match its immutable inputs")

    @classmethod
    def create(
        cls,
        *,
        decision_timestamp: TimestampNs,
        portfolio_state: PortfolioState,
        eligibility: tuple[InstrumentEligibility, ...],
        alpha_estimates: tuple[AlphaEstimate, ...],
        covariance_estimate: CovarianceEstimate | None,
        constraint_configuration: ConstraintConfiguration,
        liquidity_capacities: tuple[LiquidityCapacity, ...],
        cost_model: Stage6TransitionCostModel,
        risk_aversion: float,
        solver_configuration: SolverConfiguration | None = None,
    ) -> OptimizationProblem:
        ordered_eligibility = tuple(sorted(eligibility, key=lambda item: str(item.instrument_id)))
        ordered_alpha = tuple(sorted(alpha_estimates, key=lambda item: str(item.instrument_id)))
        ordered_liquidity = tuple(
            sorted(liquidity_capacities, key=lambda item: str(item.instrument_id))
        )
        solver_config = solver_configuration or SolverConfiguration()
        payload = cls._snapshot_payload(
            decision_timestamp,
            portfolio_state,
            ordered_eligibility,
            ordered_alpha,
            covariance_estimate,
            constraint_configuration,
            ordered_liquidity,
            cost_model,
            risk_aversion,
            solver_config,
        )
        snapshot_id = sha256(canonical_json_bytes(payload)).hexdigest()
        return cls(
            snapshot_id,
            decision_timestamp,
            portfolio_state,
            ordered_eligibility,
            ordered_alpha,
            covariance_estimate,
            constraint_configuration,
            ordered_liquidity,
            cost_model,
            risk_aversion,
            solver_config,
        )

    def _calculate_snapshot_id(self) -> str:
        return sha256(
            canonical_json_bytes(
                self._snapshot_payload(
                    self.decision_timestamp,
                    self.portfolio_state,
                    self.eligibility,
                    self.alpha_estimates,
                    self.covariance_estimate,
                    self.constraint_configuration,
                    self.liquidity_capacities,
                    self.cost_model,
                    self.risk_aversion,
                    self.solver_configuration,
                )
            )
        ).hexdigest()

    @staticmethod
    def _snapshot_payload(
        decision_timestamp: TimestampNs,
        portfolio_state: PortfolioState,
        eligibility: tuple[InstrumentEligibility, ...],
        alpha_estimates: tuple[AlphaEstimate, ...],
        covariance_estimate: CovarianceEstimate | None,
        constraint_configuration: ConstraintConfiguration,
        liquidity_capacities: tuple[LiquidityCapacity, ...],
        cost_model: Stage6TransitionCostModel,
        risk_aversion: float,
        solver_configuration: SolverConfiguration,
    ) -> dict[str, object]:
        return {
            "decision_timestamp": decision_timestamp,
            "portfolio_snapshot_id": portfolio_state.snapshot_id,
            "eligibility": eligibility,
            "alpha_estimate_ids": tuple(item.alpha_estimate_id for item in alpha_estimates),
            "covariance": (
                None
                if covariance_estimate is None
                else {
                    "instrument_ids": covariance_estimate.instrument_ids,
                    "raw_covariance_matrix": covariance_estimate.raw_covariance_matrix,
                    "covariance_matrix": covariance_estimate.covariance_matrix,
                    "correlation_matrix": covariance_estimate.correlation_matrix,
                    "variances": covariance_estimate.variances,
                    "observation_count": covariance_estimate.observation_count,
                    "window_start": covariance_estimate.window_start,
                    "window_end": covariance_estimate.window_end,
                    "return_convention": covariance_estimate.return_convention,
                    "frequency": covariance_estimate.frequency,
                    "missing_data_policy": covariance_estimate.missing_data_policy,
                    "periods_per_year": covariance_estimate.periods_per_year,
                    "regularization": covariance_estimate.regularization,
                    "regularization_parameter": covariance_estimate.regularization_parameter,
                    "configuration_hash": covariance_estimate.configuration_hash,
                    "feature_result_ids": covariance_estimate.feature_result_ids,
                    "lineage_digest": covariance_estimate.lineage_digest,
                    "diagnostics": {
                        "input_observation_count": (
                            covariance_estimate.diagnostics.input_observation_count
                        ),
                        "observation_count": covariance_estimate.diagnostics.observation_count,
                        "future_observation_count": (
                            covariance_estimate.diagnostics.future_observation_count
                        ),
                        "invalid_observation_count": (
                            covariance_estimate.diagnostics.invalid_observation_count
                        ),
                        "incomplete_timestamp_count": (
                            covariance_estimate.diagnostics.incomplete_timestamp_count
                        ),
                        "missing_by_instrument": (
                            covariance_estimate.diagnostics.missing_by_instrument
                        ),
                        "symmetry_error": covariance_estimate.diagnostics.symmetry_error,
                        "raw_minimum_eigenvalue": (
                            covariance_estimate.diagnostics.raw_minimum_eigenvalue
                        ),
                        "final_minimum_eigenvalue": (
                            covariance_estimate.diagnostics.final_minimum_eigenvalue
                        ),
                        "maximum_eigenvalue": (
                            covariance_estimate.diagnostics.maximum_eigenvalue
                        ),
                        "condition_number": (
                            covariance_estimate.diagnostics.condition_number
                            if math.isfinite(covariance_estimate.diagnostics.condition_number)
                            else "INF"
                        ),
                        "positive_semidefinite": (
                            covariance_estimate.diagnostics.positive_semidefinite
                        ),
                        "regularization_applied": (
                            covariance_estimate.diagnostics.regularization_applied
                        ),
                        "numerical_tolerance": (
                            covariance_estimate.diagnostics.numerical_tolerance
                        ),
                    },
                }
            ),
            "constraint_configuration": constraint_configuration,
            "liquidity_capacities": liquidity_capacities,
            "cost_model_identity": cost_model.model_identity,
            "cost_model_reference_prices": cost_model.reference_prices,
            "risk_aversion": risk_aversion,
            "solver_configuration": solver_configuration,
        }

    @property
    def eligible_long_instrument_ids(self) -> tuple[InstrumentId, ...]:
        return tuple(
            item.instrument_id
            for item in self.eligibility
            if item.valid and item.signal_direction is SignalDirection.LONG
        )
