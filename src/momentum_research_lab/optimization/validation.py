"""Independent post-optimization risk validation and decision."""

from __future__ import annotations

import math
import platform
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from hashlib import sha256

import numpy as np
from numpy.typing import NDArray

from momentum_research_lab.domain.enums import SignalDirection
from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.optimization.alpha import (
    AlphaInputError,
    validate_alpha_estimates,
)
from momentum_research_lab.optimization.constraints import (
    ConstraintEvaluationInput,
    ConstraintEvaluationReport,
    ConstraintOutcome,
    PortfolioConstraintEvaluator,
    TransitionCostEstimate,
    TurnoverConvention,
)
from momentum_research_lab.optimization.problem import OptimizationProblem
from momentum_research_lab.optimization.results import (
    CovarianceMetadata,
    OptimizationResult,
)
from momentum_research_lab.optimization.risk import PortfolioRiskMetrics
from momentum_research_lab.optimization.solver import SolverStatus


class RiskDecision(StrEnum):
    """Independent decision for an optimizer proposal."""

    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    INDETERMINATE = "INDETERMINATE"


class RiskValidationCode(StrEnum):
    """Stable machine-readable reasons for a non-approved validation."""

    INPUT_SNAPSHOT_MISMATCH = "INPUT_SNAPSHOT_MISMATCH"
    DECISION_TIMESTAMP_MISMATCH = "DECISION_TIMESTAMP_MISMATCH"
    PORTFOLIO_ID_MISMATCH = "PORTFOLIO_ID_MISMATCH"
    TARGET_UNIVERSE_MISMATCH = "TARGET_UNIVERSE_MISMATCH"
    CURRENT_WEIGHTS_MISMATCH = "CURRENT_WEIGHTS_MISMATCH"
    INELIGIBLE_ALLOCATION = "INELIGIBLE_ALLOCATION"
    SOLVER_STATUS_INVALID = "SOLVER_STATUS_INVALID"
    SOLVER_WEIGHT_MISMATCH = "SOLVER_WEIGHT_MISMATCH"
    MISSING_COVARIANCE = "MISSING_COVARIANCE"
    INVALID_COVARIANCE = "INVALID_COVARIANCE"
    COVARIANCE_METADATA_MISMATCH = "COVARIANCE_METADATA_MISMATCH"
    INVALID_ALPHA = "INVALID_ALPHA"
    ALPHA_REFERENCE_MISMATCH = "ALPHA_REFERENCE_MISMATCH"
    EXPECTED_RETURN_MISMATCH = "EXPECTED_RETURN_MISMATCH"
    RISK_METRIC_MISMATCH = "RISK_METRIC_MISMATCH"
    COST_RECOMPUTATION_FAILURE = "COST_RECOMPUTATION_FAILURE"
    TRANSITION_COST_MISMATCH = "TRANSITION_COST_MISMATCH"
    TURNOVER_MISMATCH = "TURNOVER_MISMATCH"
    CONSTRAINT_REJECTION = "CONSTRAINT_REJECTION"
    CONSTRAINT_REPORT_MISMATCH = "CONSTRAINT_REPORT_MISMATCH"
    OBJECTIVE_MISMATCH = "OBJECTIVE_MISMATCH"
    REPRODUCIBILITY_METADATA_MISMATCH = "REPRODUCIBILITY_METADATA_MISMATCH"
    VALIDATION_CALCULATION_FAILURE = "VALIDATION_CALCULATION_FAILURE"


@dataclass(frozen=True, slots=True)
class RiskValidationConfiguration:
    """Numerical reconciliation policy; contains no unstated economic risk limits."""

    relative_tolerance: float = 1e-10
    absolute_tolerance: float = 1e-12
    numerical_policy_version: str = "stage-7.3-independent-risk-v1"

    def __post_init__(self) -> None:
        for name, value in (
            ("relative_tolerance", self.relative_tolerance),
            ("absolute_tolerance", self.absolute_tolerance),
        ):
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{name} must be finite and positive")
        if not self.numerical_policy_version.strip():
            raise ValueError("risk validation numerical policy version must be nonempty")

    @property
    def configuration_hash(self) -> str:
        return sha256(canonical_json_bytes(self)).hexdigest()


@dataclass(frozen=True, slots=True)
class RiskValidationReport:
    """Immutable, content-addressed independent validation decision."""

    validation_id: str
    optimization_id: str
    input_snapshot_id: str
    decision_timestamp: TimestampNs
    portfolio_id: str
    decision: RiskDecision
    failure_codes: tuple[RiskValidationCode, ...]
    diagnostics: tuple[str, ...]
    risk_metrics: PortfolioRiskMetrics | None
    expected_return_per_period: float | None
    transition_cost: TransitionCostEstimate | None
    turnover: Decimal | None
    constraint_report: ConstraintEvaluationReport | None
    configuration_hash: str
    reproducibility_metadata: tuple[tuple[str, str], ...]

    def __post_init__(self) -> None:
        for digest in (
            self.validation_id,
            self.optimization_id,
            self.input_snapshot_id,
            self.configuration_hash,
        ):
            if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
                raise ValueError("risk validation identifiers must be lowercase SHA-256")
        if not self.portfolio_id.strip():
            raise ValueError("risk validation portfolio ID must be nonempty")
        if self.failure_codes != tuple(sorted(set(self.failure_codes), key=str)):
            raise ValueError("risk validation failure codes must be unique and ordered")
        if self.diagnostics != tuple(sorted(set(self.diagnostics))):
            raise ValueError("risk validation diagnostics must be unique and ordered")
        if self.reproducibility_metadata != tuple(sorted(set(self.reproducibility_metadata))):
            raise ValueError("risk validation metadata must be unique and ordered")
        if self.decision is RiskDecision.APPROVED:
            if self.failure_codes:
                raise ValueError("approved risk validation cannot contain failure codes")
            if (
                self.risk_metrics is None
                or self.expected_return_per_period is None
                or self.transition_cost is None
                or self.turnover is None
                or self.constraint_report is None
            ):
                raise ValueError("approved risk validation requires complete recomputed evidence")
        elif not self.failure_codes:
            raise ValueError("non-approved risk validation requires an explicit failure code")
        if self.expected_return_per_period is not None and not math.isfinite(
            self.expected_return_per_period
        ):
            raise ValueError("recomputed expected return must be finite")
        if self.turnover is not None and (not self.turnover.is_finite() or self.turnover < 0):
            raise ValueError("recomputed turnover must be finite and nonnegative")
        if self.risk_metrics is not None:
            risk_values = (
                self.risk_metrics.variance,
                self.risk_metrics.volatility,
                self.risk_metrics.component_contribution_sum,
                self.risk_metrics.annualized_volatility,
            )
            if any(value is not None and not math.isfinite(value) for value in risk_values):
                raise ValueError("independent risk metrics must be finite")
            if self.risk_metrics.variance < 0 or self.risk_metrics.volatility < 0:
                raise ValueError("independent variance and volatility must be nonnegative")
            if (
                self.risk_metrics.annualized_volatility is not None
                and self.risk_metrics.annualized_volatility < 0
            ):
                raise ValueError("independent annualized volatility must be nonnegative")
            if self.risk_metrics.zero_volatility and (
                self.risk_metrics.marginal_contributions is not None
                or self.risk_metrics.component_contributions is not None
                or self.risk_metrics.component_contribution_sum is not None
            ):
                raise ValueError("zero-volatility metrics must preserve undefined contributions")
            if not self.risk_metrics.zero_volatility and (
                self.risk_metrics.marginal_contributions is None
                or self.risk_metrics.component_contributions is None
                or self.risk_metrics.component_contribution_sum is None
            ):
                raise ValueError("nonzero-volatility metrics require risk contributions")
            if self.risk_metrics.component_contributions is not None and (
                len(self.risk_metrics.component_contributions)
                != len(self.risk_metrics.marginal_contributions or ())
            ):
                raise ValueError("marginal and component risk contribution dimensions differ")
            if self.risk_metrics.component_contribution_sum is not None and not math.isclose(
                self.risk_metrics.component_contribution_sum,
                self.risk_metrics.volatility,
                rel_tol=1e-10,
                abs_tol=1e-12,
            ):
                raise ValueError("component risk contributions must reconcile to volatility")
            for contributions in (
                self.risk_metrics.marginal_contributions,
                self.risk_metrics.component_contributions,
            ):
                if contributions is not None and any(
                    not math.isfinite(value) for value in contributions
                ):
                    raise ValueError("independent risk contributions must be finite")
        if self.decision is RiskDecision.APPROVED and (
            self.constraint_report is None
            or self.constraint_report.outcome is not ConstraintOutcome.SATISFIED
        ):
            raise ValueError("approved risk validation requires a satisfied constraint report")
        if self.validation_id != self._calculate_id():
            raise ValueError("risk validation ID does not match immutable report content")

    @classmethod
    def create(
        cls,
        *,
        optimization_id: str,
        input_snapshot_id: str,
        decision_timestamp: TimestampNs,
        portfolio_id: str,
        decision: RiskDecision,
        failure_codes: tuple[RiskValidationCode, ...],
        diagnostics: tuple[str, ...],
        risk_metrics: PortfolioRiskMetrics | None,
        expected_return_per_period: float | None,
        transition_cost: TransitionCostEstimate | None,
        turnover: Decimal | None,
        constraint_report: ConstraintEvaluationReport | None,
        configuration_hash: str,
        reproducibility_metadata: tuple[tuple[str, str], ...],
    ) -> RiskValidationReport:
        ordered_codes = tuple(sorted(set(failure_codes), key=str))
        ordered_diagnostics = tuple(sorted(set(diagnostics)))
        ordered_metadata = tuple(sorted(set(reproducibility_metadata)))
        payload = cls._content_payload(
            optimization_id,
            input_snapshot_id,
            decision_timestamp,
            portfolio_id,
            decision,
            ordered_codes,
            ordered_diagnostics,
            risk_metrics,
            expected_return_per_period,
            transition_cost,
            turnover,
            constraint_report,
            configuration_hash,
            ordered_metadata,
        )
        return cls(
            sha256(canonical_json_bytes(payload)).hexdigest(),
            optimization_id,
            input_snapshot_id,
            decision_timestamp,
            portfolio_id,
            decision,
            ordered_codes,
            ordered_diagnostics,
            risk_metrics,
            expected_return_per_period,
            transition_cost,
            turnover,
            constraint_report,
            configuration_hash,
            ordered_metadata,
        )

    def _calculate_id(self) -> str:
        return sha256(
            canonical_json_bytes(
                self._content_payload(
                    self.optimization_id,
                    self.input_snapshot_id,
                    self.decision_timestamp,
                    self.portfolio_id,
                    self.decision,
                    self.failure_codes,
                    self.diagnostics,
                    self.risk_metrics,
                    self.expected_return_per_period,
                    self.transition_cost,
                    self.turnover,
                    self.constraint_report,
                    self.configuration_hash,
                    self.reproducibility_metadata,
                )
            )
        ).hexdigest()

    @staticmethod
    def _content_payload(
        optimization_id: str,
        input_snapshot_id: str,
        decision_timestamp: TimestampNs,
        portfolio_id: str,
        decision: RiskDecision,
        failure_codes: tuple[RiskValidationCode, ...],
        diagnostics: tuple[str, ...],
        risk_metrics: PortfolioRiskMetrics | None,
        expected_return_per_period: float | None,
        transition_cost: TransitionCostEstimate | None,
        turnover: Decimal | None,
        constraint_report: ConstraintEvaluationReport | None,
        configuration_hash: str,
        reproducibility_metadata: tuple[tuple[str, str], ...],
    ) -> dict[str, object]:
        return {
            "optimization_id": optimization_id,
            "input_snapshot_id": input_snapshot_id,
            "decision_timestamp": decision_timestamp,
            "portfolio_id": portfolio_id,
            "decision": decision,
            "failure_codes": failure_codes,
            "diagnostics": diagnostics,
            "risk_metrics": risk_metrics,
            "expected_return_per_period": expected_return_per_period,
            "transition_cost": transition_cost,
            "turnover": turnover,
            "constraint_report": constraint_report,
            "configuration_hash": configuration_hash,
            "reproducibility_metadata": reproducibility_metadata,
        }


class IndependentRiskValidationEngine:
    """Recomputes risk and constraint evidence without trusting optimizer metrics."""

    def __init__(
        self,
        configuration: RiskValidationConfiguration | None = None,
    ) -> None:
        self.configuration = configuration or RiskValidationConfiguration()

    def validate(
        self,
        problem: OptimizationProblem,
        result: OptimizationResult,
    ) -> RiskValidationReport:
        failures: list[RiskValidationCode] = []
        indeterminate: list[RiskValidationCode] = []
        diagnostics: list[str] = []

        def reject(code: RiskValidationCode, diagnostic: str) -> None:
            failures.append(code)
            diagnostics.append(diagnostic)

        def defer(code: RiskValidationCode, diagnostic: str) -> None:
            indeterminate.append(code)
            diagnostics.append(diagnostic)

        if result.input_snapshot_id != problem.input_snapshot_id:
            reject(
                RiskValidationCode.INPUT_SNAPSHOT_MISMATCH,
                "optimization result does not belong to the supplied immutable input snapshot",
            )
        if result.decision_timestamp != problem.decision_timestamp:
            reject(
                RiskValidationCode.DECISION_TIMESTAMP_MISMATCH,
                "optimization result decision timestamp differs from the problem",
            )
        if result.portfolio_id != problem.portfolio_state.portfolio_id:
            reject(
                RiskValidationCode.PORTFOLIO_ID_MISMATCH,
                "optimization result portfolio ID differs from the account snapshot",
            )
        if result.current_weights != problem.portfolio_state.current_weights:
            reject(
                RiskValidationCode.CURRENT_WEIGHTS_MISMATCH,
                "optimization result current weights differ from the immutable account snapshot",
            )
        if result.solver_result.status not in (
            SolverStatus.OPTIMAL,
            SolverStatus.ACCEPTABLE_CONVERGED,
        ):
            reject(
                RiskValidationCode.SOLVER_STATUS_INVALID,
                "optimizer solver status is not an accepted convergence state",
            )

        expected_universe = tuple(
            sorted((item.instrument_id for item in problem.eligibility), key=str)
        )
        target_ids = tuple(item.instrument_id for item in result.target_weights)
        if target_ids != expected_universe:
            reject(
                RiskValidationCode.TARGET_UNIVERSE_MISMATCH,
                "target weights do not exactly cover the canonical eligibility universe",
            )
        target_by_id = {item.instrument_id: item.weight for item in result.target_weights}
        eligibility_by_id = {item.instrument_id: item for item in problem.eligibility}
        for instrument_id, eligibility in eligibility_by_id.items():
            weight = target_by_id.get(instrument_id)
            if weight is None:
                continue
            if (
                not eligibility.valid or eligibility.signal_direction is not SignalDirection.LONG
            ) and weight != 0:
                reject(
                    RiskValidationCode.INELIGIBLE_ALLOCATION,
                    f"ineligible or FLAT instrument {instrument_id} has a nonzero target weight",
                )

        covariance = problem.covariance_estimate
        if covariance is None:
            defer(
                RiskValidationCode.MISSING_COVARIANCE,
                "independent risk validation requires the original covariance estimate",
            )
            decision = RiskDecision.REJECTED if failures else RiskDecision.INDETERMINATE
            return self._report(
                problem,
                result,
                decision,
                failures + indeterminate,
                diagnostics,
            )

        if covariance.instrument_ids != problem.eligible_long_instrument_ids:
            reject(
                RiskValidationCode.INVALID_COVARIANCE,
                "covariance instrument order differs from the eligible LONG universe",
            )
        if not covariance.diagnostics.positive_semidefinite:
            reject(
                RiskValidationCode.INVALID_COVARIANCE,
                "covariance diagnostics do not certify a positive-semidefinite matrix",
            )
        if len(result.solver_result.weights) != len(covariance.instrument_ids) or any(
            not self._close(
                float(result.solver_result.weights[index]),
                float(target_by_id.get(instrument_id, Decimal(0))),
            )
            for index, instrument_id in enumerate(covariance.instrument_ids)
        ):
            reject(
                RiskValidationCode.SOLVER_WEIGHT_MISMATCH,
                "solver vector does not reconcile with target weights "
                "in covariance instrument order",
            )
        if result.covariance_metadata != CovarianceMetadata.from_estimate(covariance):
            reject(
                RiskValidationCode.COVARIANCE_METADATA_MISMATCH,
                "optimization covariance metadata differs from the original covariance estimate",
            )

        risk_metrics: PortfolioRiskMetrics | None = None
        expected_return: float | None = None
        transition_cost: TransitionCostEstimate | None = None
        turnover: Decimal | None = None
        independent_report: ConstraintEvaluationReport | None = None

        try:
            alpha = validate_alpha_estimates(
                problem.eligible_long_instrument_ids,
                problem.alpha_estimates,
                decision_timestamp=problem.decision_timestamp,
                return_convention=covariance.return_convention,
                frequency=covariance.frequency,
            )
            if tuple(sorted(item.alpha_estimate_id for item in alpha)) != result.alpha_estimate_ids:
                reject(
                    RiskValidationCode.ALPHA_REFERENCE_MISMATCH,
                    "optimization alpha estimate references differ from the immutable "
                    "problem inputs",
                )
            alpha_by_id: dict[InstrumentId, float] = {}
            for item in alpha:
                if item.expected_return_per_period is None:
                    raise ValueError("alpha forecast is missing its expected-return value")
                alpha_by_id[item.instrument_id] = item.expected_return_per_period
            expected_return = math.fsum(
                alpha_by_id[instrument_id] * float(target_by_id[instrument_id])
                for instrument_id in covariance.instrument_ids
            )
            if not self._close(expected_return, result.expected_return_per_period):
                reject(
                    RiskValidationCode.EXPECTED_RETURN_MISMATCH,
                    "independently recomputed expected return does not reconcile with "
                    "the optimizer result",
                )
        except (AlphaInputError, ArithmeticError, KeyError, TypeError, ValueError) as exc:
            defer(
                RiskValidationCode.INVALID_ALPHA,
                f"independent alpha validation could not complete: {exc}",
            )

        try:
            risk_metrics = self._independent_risk_metrics(
                covariance.covariance_matrix,
                covariance.instrument_ids,
                target_by_id,
                covariance.periods_per_year,
            )
            if not self._risk_metrics_match(risk_metrics, result.risk_metrics):
                reject(
                    RiskValidationCode.RISK_METRIC_MISMATCH,
                    "independently recomputed portfolio risk metrics do not reconcile",
                )
            if (
                not self._close(risk_metrics.variance, result.estimated_portfolio_variance)
                or not self._close(risk_metrics.volatility, result.estimated_portfolio_volatility)
                or not self._optional_close(
                    risk_metrics.annualized_volatility, result.annualized_volatility
                )
            ):
                reject(
                    RiskValidationCode.RISK_METRIC_MISMATCH,
                    "top-level optimizer risk fields do not reconcile with independent "
                    "calculations",
                )
        except (
            ArithmeticError,
            FloatingPointError,
            TypeError,
            ValueError,
            np.linalg.LinAlgError,
        ) as exc:
            defer(
                RiskValidationCode.INVALID_COVARIANCE,
                f"independent covariance/risk calculation could not complete: {exc}",
            )

        try:
            transition_cost = problem.cost_model.estimate(
                result.target_weights,
                result.current_weights,
                problem.portfolio_state.nav,
                decision_timestamp=problem.decision_timestamp,
            )
            if transition_cost != result.estimated_transition_cost:
                reject(
                    RiskValidationCode.TRANSITION_COST_MISMATCH,
                    "independently recomputed transition cost differs from the optimizer result",
                )
        except (ArithmeticError, TypeError, ValueError) as exc:
            defer(
                RiskValidationCode.COST_RECOMPUTATION_FAILURE,
                f"independent transition-cost recomputation could not complete: {exc}",
            )

        current_by_id = {
            item.instrument_id: item.weight for item in problem.portfolio_state.current_weights
        }
        turnover_l1 = sum(
            (
                abs(
                    target_by_id.get(instrument_id, Decimal(0))
                    - current_by_id.get(instrument_id, Decimal(0))
                )
                for instrument_id in expected_universe
            ),
            start=Decimal(0),
        )
        turnover = (
            turnover_l1 / 2
            if problem.constraint_configuration.turnover_convention
            is TurnoverConvention.ONE_WAY_HALF_L1
            else turnover_l1
        )
        if not self._close(float(turnover), float(result.turnover)):
            reject(
                RiskValidationCode.TURNOVER_MISMATCH,
                "independently recomputed turnover differs from the optimizer result",
            )

        if transition_cost is not None:
            try:
                evaluation_input = ConstraintEvaluationInput(
                    problem.decision_timestamp,
                    problem.input_snapshot_id,
                    result.target_weights,
                    result.current_weights,
                    problem.eligibility,
                    problem.portfolio_state.nav,
                    problem.portfolio_state.available_cash,
                    problem.liquidity_capacities,
                    transition_cost,
                )
                independent_report = PortfolioConstraintEvaluator(
                    problem.constraint_configuration
                ).evaluate(evaluation_input)
                if independent_report.outcome is not ConstraintOutcome.SATISFIED:
                    reject(
                        RiskValidationCode.CONSTRAINT_REJECTION,
                        "independent Stage 7.1 evaluation did not satisfy all enabled constraints",
                    )
                if independent_report != result.constraint_report:
                    reject(
                        RiskValidationCode.CONSTRAINT_REPORT_MISMATCH,
                        "independent Stage 7.1 report differs from the optimizer's recorded report",
                    )
                if independent_report.turnover != result.turnover:
                    reject(
                        RiskValidationCode.TURNOVER_MISMATCH,
                        "Stage 7.1 turnover does not reconcile with independent turnover",
                    )
            except (ArithmeticError, KeyError, TypeError, ValueError) as exc:
                defer(
                    RiskValidationCode.CONSTRAINT_REJECTION,
                    f"independent Stage 7.1 evaluation could not complete: {exc}",
                )

        if expected_return is not None and risk_metrics is not None and transition_cost is not None:
            cost_ratio = float(transition_cost.amount.amount / problem.portfolio_state.nav.amount)
            objective = (
                expected_return - (problem.risk_aversion / 2.0) * risk_metrics.variance - cost_ratio
            )
            if not self._close(objective, result.objective_value):
                reject(
                    RiskValidationCode.OBJECTIVE_MISMATCH,
                    "independently recomputed mean-variance objective differs from "
                    "the optimizer result",
                )
            solver_objective = result.solver_result.objective_value
            if solver_objective is None or not self._close(-objective, solver_objective):
                reject(
                    RiskValidationCode.OBJECTIVE_MISMATCH,
                    "solver minimization objective does not reconcile with independently "
                    "recomputed utility",
                )

        expected_metadata = dict(result.reproducibility_metadata)
        alpha_model = problem.alpha_estimates[0] if problem.alpha_estimates else None
        required_metadata = {
            "covariance_configuration_hash": covariance.configuration_hash,
            "constraint_configuration_hash": sha256(
                canonical_json_bytes(problem.constraint_configuration)
            ).hexdigest(),
            "constraint_policy_version": problem.constraint_configuration.policy_version,
            "solver_configuration_hash": sha256(
                canonical_json_bytes(problem.solver_configuration)
            ).hexdigest(),
            "solver_identity": result.solver_result.solver_identity,
            "cost_model_id": problem.cost_model.model_identity[0],
            "cost_model_version": problem.cost_model.model_identity[1],
            "cost_scenario_id": problem.cost_model.model_identity[2],
            "cost_configuration_hash": problem.cost_model.model_identity[3],
        }
        if alpha_model is not None:
            required_metadata.update(
                {
                    "alpha_model_id": alpha_model.model_id,
                    "alpha_model_version": alpha_model.model_version,
                    "alpha_configuration_hash": alpha_model.configuration_hash,
                }
            )
        if any(expected_metadata.get(key) != value for key, value in required_metadata.items()):
            reject(
                RiskValidationCode.REPRODUCIBILITY_METADATA_MISMATCH,
                "optimizer reproducibility metadata does not match the immutable problem inputs",
            )

        if failures:
            decision = RiskDecision.REJECTED
        elif indeterminate:
            decision = RiskDecision.INDETERMINATE
        else:
            decision = RiskDecision.APPROVED
        return self._report(
            problem,
            result,
            decision,
            failures + indeterminate,
            diagnostics,
            risk_metrics=risk_metrics,
            expected_return=expected_return,
            transition_cost=transition_cost,
            turnover=turnover,
            constraint_report=independent_report,
        )

    def _independent_risk_metrics(
        self,
        covariance_matrix: tuple[tuple[float, ...], ...],
        instrument_ids: tuple[InstrumentId, ...],
        target_by_id: dict[InstrumentId, Decimal],
        periods_per_year: int | None,
    ) -> PortfolioRiskMetrics:
        weights = np.asarray(
            [float(target_by_id[instrument_id]) for instrument_id in instrument_ids],
            dtype=np.float64,
        )
        matrix: NDArray[np.float64] = np.asarray(covariance_matrix, dtype=np.float64)
        expected_shape = (len(instrument_ids), len(instrument_ids))
        if matrix.shape != expected_shape or not np.isfinite(matrix).all():
            raise ValueError("independent covariance matrix dimensions or values are invalid")
        if not np.isfinite(weights).all():
            raise ValueError("independent portfolio weights must be finite")
        if not np.allclose(
            matrix,
            matrix.T,
            rtol=self.configuration.relative_tolerance,
            atol=self.configuration.absolute_tolerance,
        ):
            raise ValueError("independent covariance matrix is not symmetric")
        eigenvalues = np.linalg.eigvalsh(matrix)
        if not np.isfinite(eigenvalues).all():
            raise ValueError("independent covariance eigenvalues are non-finite")
        spectral_scale = max(
            float(np.max(np.abs(eigenvalues))),
            float(np.finfo(np.float64).tiny),
        )
        psd_tolerance = self.configuration.relative_tolerance * spectral_scale
        if float(eigenvalues[0]) < -psd_tolerance:
            raise ValueError("independent covariance matrix is not positive semidefinite")

        with np.errstate(over="ignore", invalid="ignore"):
            variance = float(weights @ matrix @ weights)
            variance_scale = max(
                float(np.linalg.norm(matrix, ord=2)) * float(np.linalg.norm(weights)) ** 2,
                float(np.finfo(np.float64).tiny),
            )
        if not math.isfinite(variance_scale):
            raise ValueError("independent portfolio risk scale is non-finite")
        variance_tolerance = self.configuration.relative_tolerance * variance_scale
        if not math.isfinite(variance) or variance < -variance_tolerance:
            raise ValueError("independent portfolio variance is invalid")
        variance = max(variance, 0.0)
        volatility = math.sqrt(variance)
        zero_volatility = variance <= variance_tolerance
        if zero_volatility:
            marginal = None
            component = None
            component_sum = None
        else:
            with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
                marginal_values = (matrix @ weights) / volatility
                component_values = weights * marginal_values
            if not np.isfinite(marginal_values).all() or not np.isfinite(component_values).all():
                raise ValueError("independent risk contributions are non-finite")
            marginal = tuple(float(value) for value in marginal_values)
            component = tuple(float(value) for value in component_values)
            component_sum = math.fsum(component)
            if not self._close(component_sum, volatility):
                raise ValueError("independent component risk contributions do not reconcile")
        annualized = (
            volatility * math.sqrt(periods_per_year) if periods_per_year is not None else None
        )
        if not math.isfinite(volatility) or (
            annualized is not None and not math.isfinite(annualized)
        ):
            raise ValueError("independent portfolio volatility is non-finite")
        return PortfolioRiskMetrics(
            variance,
            volatility,
            marginal,
            component,
            component_sum,
            zero_volatility,
            annualized,
        )

    def _risk_metrics_match(
        self,
        actual: PortfolioRiskMetrics,
        expected: PortfolioRiskMetrics,
    ) -> bool:
        if not self._close(actual.variance, expected.variance):
            return False
        if not self._close(actual.volatility, expected.volatility):
            return False
        if actual.zero_volatility is not expected.zero_volatility:
            return False
        if not self._optional_close(actual.annualized_volatility, expected.annualized_volatility):
            return False
        if not self._tuple_close(actual.marginal_contributions, expected.marginal_contributions):
            return False
        if not self._tuple_close(actual.component_contributions, expected.component_contributions):
            return False
        return self._optional_close(
            actual.component_contribution_sum, expected.component_contribution_sum
        )

    def _close(self, left: float, right: float) -> bool:
        return math.isclose(
            left,
            right,
            rel_tol=self.configuration.relative_tolerance,
            abs_tol=self.configuration.absolute_tolerance,
        )

    def _optional_close(self, left: float | None, right: float | None) -> bool:
        if left is None or right is None:
            return left is right
        return self._close(left, right)

    def _tuple_close(
        self,
        left: tuple[float, ...] | None,
        right: tuple[float, ...] | None,
    ) -> bool:
        if left is None or right is None:
            return left is right
        return len(left) == len(right) and all(
            self._close(a, b) for a, b in zip(left, right, strict=True)
        )

    def _report(
        self,
        problem: OptimizationProblem,
        result: OptimizationResult,
        decision: RiskDecision,
        failure_codes: list[RiskValidationCode],
        diagnostics: list[str],
        *,
        risk_metrics: PortfolioRiskMetrics | None = None,
        expected_return: float | None = None,
        transition_cost: TransitionCostEstimate | None = None,
        turnover: Decimal | None = None,
        constraint_report: ConstraintEvaluationReport | None = None,
    ) -> RiskValidationReport:
        return RiskValidationReport.create(
            optimization_id=result.optimization_id,
            input_snapshot_id=problem.input_snapshot_id,
            decision_timestamp=problem.decision_timestamp,
            portfolio_id=problem.portfolio_state.portfolio_id,
            decision=decision,
            failure_codes=tuple(failure_codes),
            diagnostics=tuple(diagnostics),
            risk_metrics=risk_metrics,
            expected_return_per_period=expected_return,
            transition_cost=transition_cost,
            turnover=turnover,
            constraint_report=constraint_report,
            configuration_hash=self.configuration.configuration_hash,
            reproducibility_metadata=(
                ("numpy_version", np.__version__),
                ("python_version", platform.python_version()),
                ("risk_validation_policy_version", self.configuration.numerical_policy_version),
            ),
        )
