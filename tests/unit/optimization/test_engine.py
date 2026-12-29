"""End-to-end constrained optimizer tests against accepted Stage 5/6 contracts."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from decimal import Decimal

import pytest

from momentum_research_lab.domain.enums import MarketDataInterval, OrderSide, SignalDirection
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    InstrumentId,
    VenueId,
)
from momentum_research_lab.domain.primitives import (
    Currency,
    Money,
    Price,
    TimestampNs,
)
from momentum_research_lab.execution.costs.base import CostStatus, PriceAdjustmentResult
from momentum_research_lab.execution.costs.commission import BpsCommissionModel
from momentum_research_lab.execution.costs.cost_models import ExecutionCostEngine
from momentum_research_lab.execution.costs.slippage import FixedAdverseSlippageModel
from momentum_research_lab.execution.costs.spread import UnavailableSpreadModel
from momentum_research_lab.features.identifiers import FeatureId
from momentum_research_lab.features.metadata import FeatureValueType
from momentum_research_lab.features.results import FeatureResult
from momentum_research_lab.features.validity import FeatureValidity, FeatureValidityStatus
from momentum_research_lab.optimization.alpha import (
    AlphaEstimate,
    validate_alpha_estimates,
)
from momentum_research_lab.optimization.constraints import (
    AllocationWeight,
    ConstraintCategory,
    ConstraintConfiguration,
    ConstraintEvaluationInput,
    ConstraintOutcome,
    ConstraintRule,
    InstrumentEligibility,
    LiquidityCapacity,
    PortfolioConstraintEvaluator,
)
from momentum_research_lab.optimization.costs import (
    InstrumentReferencePrice,
    Stage6TransitionCostModel,
)
from momentum_research_lab.optimization.covariance import (
    CovarianceConfig,
    SampleCovarianceEstimator,
)
from momentum_research_lab.optimization.engine import OptimizationEngine
from momentum_research_lab.optimization.portfolio_state import PortfolioState
from momentum_research_lab.optimization.problem import OptimizationProblem
from momentum_research_lab.optimization.results import (
    CovarianceMetadata,
    OptimizationFailure,
    OptimizationFailureCode,
    OptimizationNoAllocation,
    OptimizationResult,
)
from momentum_research_lab.optimization.returns import ReturnConvention, ReturnObservation
from momentum_research_lab.optimization.risk import portfolio_risk_metrics
from momentum_research_lab.optimization.solver import SolverResult, SolverStatus
from momentum_research_lab.optimization.validation import (
    IndependentRiskValidationEngine,
    RiskDecision,
    RiskValidationCode,
    RiskValidationConfiguration,
)
from momentum_research_lab.portfolio.cash import CashState
from momentum_research_lab.portfolio.snapshots import AccountSnapshot

A = InstrumentId("BTCUSDT")
B = InstrumentId("ETHUSDT")
C = InstrumentId("SOLUSDT")
D = InstrumentId("XRPUSDT")
USDT = Currency("USDT")
BASE = 1_000_000_000_000
DAY_NS = 86_400_000_000_000
DECISION = TimestampNs(BASE + 4 * DAY_NS)
ALPHA_SIGNAL_TIMESTAMP = TimestampNs(DECISION.value - 10)
HASH_A = "a" * 64
HASH_B = "b" * 64
HASH_C = "c" * 64
HASH_D = "d" * 64
HASH_E = "e" * 64
HASH_F = "f" * 64


@dataclass(frozen=True, slots=True)
class ZeroPriceAdjustment:
    model_id: str
    model_version: str = "1.0.0"

    def adjust(
        self, quantity: object, reference_price: Price, side: OrderSide
    ) -> PriceAdjustmentResult:
        del quantity, side
        return PriceAdjustmentResult(
            CostStatus.ZERO,
            reference_price.amount,
            reference_price.amount,
            Decimal(0),
            Decimal(0),
            self.model_id,
            self.model_version,
        )


def cost_model(*, unavailable_spread: bool = False) -> Stage6TransitionCostModel:
    engine = ExecutionCostEngine(
        commission_model=BpsCommissionModel(Decimal("1")),
        slippage_model=FixedAdverseSlippageModel(Decimal("1")),
        spread_model=(
            UnavailableSpreadModel() if unavailable_spread else ZeroPriceAdjustment("ZERO_SPREAD")
        ),
        market_impact_model=ZeroPriceAdjustment("ZERO_IMPACT"),
        model_id="STAGE6_COSTS",
        model_version="1.0.0",
        scenario_id="BASELINE",
        scenario_configuration_hash=HASH_D if unavailable_spread else HASH_A,
    )
    if unavailable_spread:
        references = (
            InstrumentReferencePrice(
                A,
                Price(Decimal("100")),
                USDT,
                TimestampNs(DECISION.value - 2),
                TimestampNs(DECISION.value - 1),
                HASH_B,
            ),
            InstrumentReferencePrice(
                B,
                Price(Decimal("100")),
                USDT,
                TimestampNs(DECISION.value - 2),
                TimestampNs(DECISION.value - 1),
                HASH_C,
            ),
        )
    else:
        references = (
            InstrumentReferencePrice(
                A,
                Price(Decimal("100")),
                USDT,
                TimestampNs(DECISION.value - 2),
                TimestampNs(DECISION.value - 1),
                HASH_B,
            ),
            InstrumentReferencePrice(
                B,
                Price(Decimal("100")),
                USDT,
                TimestampNs(DECISION.value - 2),
                TimestampNs(DECISION.value - 1),
                HASH_C,
            ),
        )
    return Stage6TransitionCostModel(engine, references)


def portfolio_state() -> PortfolioState:
    snapshot = AccountSnapshot(
        "optimizer-test-account",
        DECISION,
        CashState(USDT, Decimal("10000"), Decimal(0)),
        (),
        Money(Decimal("10000"), USDT),
        Decimal(0),
        Decimal(0),
        Decimal(0),
        Decimal(0),
        Decimal(0),
        Decimal(0),
        Decimal(1),
        "VALID",
        10,
        HASH_A,
        (HASH_B,),
    )
    return PortfolioState.from_account_snapshot(snapshot, decision_timestamp=DECISION)


def eligibility() -> tuple[InstrumentEligibility, ...]:
    return (
        InstrumentEligibility(
            A,
            True,
            SignalDirection.LONG,
            source_decision_id=HASH_A,
            source_feature_result_id=HASH_B,
        ),
        InstrumentEligibility(
            B,
            True,
            SignalDirection.LONG,
            source_decision_id=HASH_C,
            source_feature_result_id=HASH_D,
        ),
        InstrumentEligibility(C, False, None, "INVALID_FEATURE", "invalid feature data"),
        InstrumentEligibility(
            D,
            True,
            SignalDirection.FLAT,
            source_decision_id=HASH_E,
            source_feature_result_id=HASH_F,
        ),
    )


def alpha_estimate(
    instrument_id: InstrumentId,
    expected_return: float,
    *,
    signal_timestamp: TimestampNs = ALPHA_SIGNAL_TIMESTAMP,
) -> AlphaEstimate:
    feature_ref = HASH_B if instrument_id == A else HASH_D
    return AlphaEstimate.create(
        instrument_id=instrument_id,
        expected_return_per_period=expected_return,
        signal_timestamp=signal_timestamp,
        available_at=TimestampNs(signal_timestamp.value + 2),
        computed_at=TimestampNs(signal_timestamp.value + 4),
        forecast_horizon_periods=1,
        frequency=MarketDataInterval.ONE_DAY,
        return_convention=ReturnConvention.SIMPLE,
        model_id="TEST_ALPHA",
        model_version="1.0.0",
        configuration_hash=HASH_A,
        feature_result_refs=(feature_ref,),
        validity=FeatureValidity(FeatureValidityStatus.VALID),
    )


def covariance_estimate():
    observations: list[ReturnObservation] = []
    series = {
        A: (0.01, 0.02, 0.03, 0.04),
        B: (0.02, 0.01, 0.04, 0.03),
    }
    for instrument_id, values in series.items():
        for index, value in enumerate(values):
            timestamp = BASE + index * DAY_NS
            result = FeatureResult.create(
                feature_id=FeatureId("price.simple_return.1d"),
                feature_version="1.0.0",
                instrument_id=instrument_id,
                venue_id=VenueId("BINANCE"),
                interval=MarketDataInterval.ONE_DAY,
                observation_ts_ns=TimestampNs(timestamp),
                available_at_ns=TimestampNs(timestamp + 1),
                computed_at_ns=TimestampNs(timestamp + 2),
                value=value,
                value_type=FeatureValueType.NUMERIC,
                unit="decimal_return",
                validity=FeatureValidity(FeatureValidityStatus.VALID),
                parameter_hash=HASH_A,
                configuration_hash=HASH_B,
                numerical_policy_version="1.0.0",
                implementation_version="1.0.0",
                dataset_id=DatasetId("daily-bars"),
                dataset_revision_id=DatasetRevisionId("daily-bars-r1"),
                lineage_digest=HASH_C,
                input_count=2,
                warmup_required=1,
                warmup_observed=1,
            )
            observations.append(ReturnObservation.from_feature_result(result))
    return SampleCovarianceEstimator(
        CovarianceConfig(
            window_size=4,
            minimum_observations=4,
            return_convention=ReturnConvention.SIMPLE,
            periods_per_year=365,
        )
    ).estimate((A, B), tuple(observations), decision_timestamp=DECISION)


def constraint_configuration(
    *,
    minimum_positions: int = 2,
) -> ConstraintConfiguration:
    return ConstraintConfiguration(
        "test-risk-policy-v1",
        (
            ConstraintRule("long-only", ConstraintCategory.LONG_ONLY),
            ConstraintRule(
                "gross-exposure",
                ConstraintCategory.GROSS_EXPOSURE,
                threshold=Decimal("0.9"),
            ),
            ConstraintRule(
                "active-group-exposure",
                ConstraintCategory.GROUP_EXPOSURE,
                scope=(A, B),
                threshold=Decimal("0.9"),
            ),
            ConstraintRule(
                "max-btc",
                ConstraintCategory.INSTRUMENT_WEIGHT,
                scope=(A,),
                maximum=Decimal("0.8"),
            ),
            ConstraintRule(
                "max-eth",
                ConstraintCategory.INSTRUMENT_WEIGHT,
                scope=(B,),
                maximum=Decimal("0.8"),
            ),
            ConstraintRule(
                "minimum-positions",
                ConstraintCategory.MIN_POSITIONS,
                threshold=Decimal(minimum_positions),
            ),
            ConstraintRule(
                "turnover",
                ConstraintCategory.TURNOVER,
                threshold=Decimal("1"),
            ),
            ConstraintRule(
                "liquidity",
                ConstraintCategory.LIQUIDITY,
                scope=(A, B),
                threshold=Decimal("10000"),
            ),
            ConstraintRule(
                "transaction-cost",
                ConstraintCategory.TRANSACTION_COST,
                threshold=Decimal("100"),
            ),
            ConstraintRule(
                "cash-feasibility",
                ConstraintCategory.CASH_FEASIBILITY,
                threshold=Decimal(0),
            ),
        ),
    )


def liquidity_capacities() -> tuple[LiquidityCapacity, ...]:
    return tuple(
        LiquidityCapacity(
            instrument_id,
            Money(Decimal("10000"), USDT),
            Decimal("0.1"),
            "20d",
            TimestampNs(DECISION.value - 1),
            HASH_A,
        )
        for instrument_id in (A, B)
    )


def make_problem(
    *,
    alpha: tuple[AlphaEstimate, ...] | None = None,
    rules: ConstraintConfiguration | None = None,
    unavailable_spread: bool = False,
) -> OptimizationProblem:
    return OptimizationProblem.create(
        decision_timestamp=DECISION,
        portfolio_state=portfolio_state(),
        eligibility=eligibility(),
        alpha_estimates=(
            (alpha_estimate(A, 0.002), alpha_estimate(B, 0.001)) if alpha is None else alpha
        ),
        covariance_estimate=covariance_estimate(),
        constraint_configuration=rules or constraint_configuration(),
        liquidity_capacities=liquidity_capacities(),
        cost_model=cost_model(unavailable_spread=unavailable_spread),
        risk_aversion=1.0,
    )


def test_optimizer_produces_valid_target_and_preserves_stage_one_precedence() -> None:
    problem = make_problem()
    result = OptimizationEngine().optimize(problem)
    assert isinstance(result, OptimizationResult)
    target = {item.instrument_id: item.weight for item in result.target_weights}
    assert target[A] > 0
    assert target[B] > 0
    assert target[C] == 0
    assert target[D] == 0
    assert sum(target.values()) <= Decimal("0.9") + Decimal("1e-8")
    assert target[A] <= Decimal("0.8") + Decimal("1e-8")
    assert target[B] <= Decimal("0.8") + Decimal("1e-8")
    assert result.constraint_report.outcome.value == "SATISFIED"
    assert result.solver_result.status.value == "OPTIMAL"
    assert result.estimated_transition_cost.amount.currency == USDT


def test_optimizer_is_deterministic_for_identical_immutable_problem() -> None:
    problem = make_problem()
    first = OptimizationEngine().optimize(problem)
    second = OptimizationEngine().optimize(problem)
    assert isinstance(first, OptimizationResult)
    assert isinstance(second, OptimizationResult)
    assert first.optimization_id == second.optimization_id
    assert first.target_weights == second.target_weights
    assert first.objective_value == second.objective_value


def test_missing_alpha_and_infeasible_constraints_return_structured_failures() -> None:
    missing = make_problem(alpha=(alpha_estimate(A, 0.002),))
    missing_result = OptimizationEngine().optimize(missing)
    assert isinstance(missing_result, OptimizationFailure)
    assert missing_result.code is OptimizationFailureCode.MISSING_ALPHA

    infeasible = make_problem(rules=constraint_configuration(minimum_positions=3))
    infeasible_result = OptimizationEngine().optimize(infeasible)
    assert isinstance(infeasible_result, OptimizationFailure)
    assert infeasible_result.code is OptimizationFailureCode.INFEASIBLE


def test_unavailable_stage_six_cost_model_cannot_be_treated_as_zero() -> None:
    problem = make_problem(unavailable_spread=True)
    result = OptimizationEngine().optimize(problem)
    assert isinstance(result, OptimizationFailure)
    assert result.code is OptimizationFailureCode.COST_ESTIMATION_FAILURE


def test_no_valid_long_instruments_produces_explicit_no_allocation() -> None:
    problem = OptimizationProblem.create(
        decision_timestamp=DECISION,
        portfolio_state=portfolio_state(),
        eligibility=(
            InstrumentEligibility(C, False, None, "INVALID_FEATURE", "invalid feature data"),
            InstrumentEligibility(D, True, SignalDirection.FLAT),
        ),
        alpha_estimates=(),
        covariance_estimate=None,
        constraint_configuration=ConstraintConfiguration("no-allocation-policy", ()),
        liquidity_capacities=(),
        cost_model=Stage6TransitionCostModel(cost_model().engine, ()),
        risk_aversion=1.0,
    )
    result = OptimizationEngine().optimize(problem)
    assert isinstance(result, OptimizationNoAllocation)
    assert all(item.weight == 0 for item in result.target_weights)
    assert result.outcome.value == "NO_ALLOCATION"


def test_fractional_minimum_positions_are_rejected_at_policy_boundary() -> None:
    with pytest.raises(ValueError, match="minimum positions threshold must be an integer"):
        ConstraintRule(
            "fractional-minimum",
            ConstraintCategory.MIN_POSITIONS,
            threshold=Decimal("2.5"),
        )


def make_optimization_result(problem: OptimizationProblem) -> OptimizationResult:
    covariance = problem.covariance_estimate
    assert covariance is not None
    alpha = validate_alpha_estimates(
        problem.eligible_long_instrument_ids,
        problem.alpha_estimates,
        decision_timestamp=problem.decision_timestamp,
        return_convention=covariance.return_convention,
        frequency=covariance.frequency,
    )
    target_by_id = {instrument_id: Decimal("0.3") for instrument_id in covariance.instrument_ids}
    target_weights = tuple(
        AllocationWeight(
            item.instrument_id,
            target_by_id.get(item.instrument_id, Decimal(0)),
        )
        for item in problem.eligibility
    )
    current_weights = problem.portfolio_state.current_weights
    transition_cost = problem.cost_model.estimate(
        target_weights,
        current_weights,
        problem.portfolio_state.nav,
        decision_timestamp=problem.decision_timestamp,
    )
    constraint_report = PortfolioConstraintEvaluator(problem.constraint_configuration).evaluate(
        ConstraintEvaluationInput(
            problem.decision_timestamp,
            problem.input_snapshot_id,
            target_weights,
            current_weights,
            problem.eligibility,
            problem.portfolio_state.nav,
            problem.portfolio_state.available_cash,
            problem.liquidity_capacities,
            transition_cost,
        )
    )
    assert constraint_report.outcome.value == "SATISFIED"
    weights = tuple(target_by_id[instrument_id] for instrument_id in covariance.instrument_ids)
    risk_metrics = portfolio_risk_metrics(
        tuple(float(weight) for weight in weights),
        covariance,
    )
    expected_return = math.fsum(
        item.expected_return_per_period * float(target_by_id[item.instrument_id])
        for item in alpha
        if item.expected_return_per_period is not None
    )
    cost_ratio = float(transition_cost.amount.amount / problem.portfolio_state.nav.amount)
    objective = expected_return - (problem.risk_aversion / 2.0) * risk_metrics.variance - cost_ratio
    solver_result = SolverResult(
        SolverStatus.OPTIMAL,
        tuple(float(weight) for weight in weights),
        -objective,
        1,
        "deterministic test fixture",
        0.0,
        0.0,
        0,
        "scipy.optimize.SLSQP/test-fixture",
    )
    reproducibility = OptimizationEngine._reproducibility_metadata(
        problem, alpha, solver_result, covariance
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
        solver_result=solver_result,
        constraint_report=constraint_report,
        covariance_metadata=CovarianceMetadata.from_estimate(covariance),
        risk_metrics=risk_metrics,
        alpha_estimate_ids=tuple(item.alpha_estimate_id for item in alpha),
        reproducibility_metadata=reproducibility,
        objective_value=objective,
    )


def _recreate_result(
    result: OptimizationResult,
    **overrides: object,
) -> OptimizationResult:
    values: dict[str, object] = {
        "input_snapshot_id": result.input_snapshot_id,
        "decision_timestamp": result.decision_timestamp,
        "portfolio_id": result.portfolio_id,
        "target_weights": result.target_weights,
        "current_weights": result.current_weights,
        "expected_return_per_period": result.expected_return_per_period,
        "estimated_portfolio_variance": result.estimated_portfolio_variance,
        "estimated_portfolio_volatility": result.estimated_portfolio_volatility,
        "annualized_volatility": result.annualized_volatility,
        "estimated_transition_cost": result.estimated_transition_cost,
        "turnover": result.turnover,
        "solver_result": result.solver_result,
        "constraint_report": result.constraint_report,
        "covariance_metadata": result.covariance_metadata,
        "risk_metrics": result.risk_metrics,
        "alpha_estimate_ids": result.alpha_estimate_ids,
        "reproducibility_metadata": result.reproducibility_metadata,
        "objective_value": result.objective_value,
    }
    values.update(overrides)
    return OptimizationResult.create(**values)


def test_independent_risk_validation_approves_and_is_deterministic() -> None:
    problem = make_problem()
    result = make_optimization_result(problem)
    validator = IndependentRiskValidationEngine()
    first = validator.validate(problem, result)
    second = validator.validate(problem, result)
    assert first.decision is RiskDecision.APPROVED
    assert first.failure_codes == ()
    assert first.risk_metrics == result.risk_metrics
    assert first.constraint_report == result.constraint_report
    assert first.validation_id == second.validation_id


def test_independent_risk_validation_rejects_tampered_risk_contributions() -> None:
    problem = make_problem()
    result = make_optimization_result(problem)
    contributions = result.risk_metrics.marginal_contributions
    assert contributions is not None
    tampered_metrics = replace(
        result.risk_metrics,
        marginal_contributions=(contributions[0] + 1.0, *contributions[1:]),
    )
    tampered = _recreate_result(result, risk_metrics=tampered_metrics)
    report = IndependentRiskValidationEngine().validate(problem, tampered)
    assert report.decision is RiskDecision.REJECTED
    assert RiskValidationCode.RISK_METRIC_MISMATCH in report.failure_codes


def test_independent_risk_validation_rejects_solver_target_weight_mismatch() -> None:
    problem = make_problem()
    result = make_optimization_result(problem)
    tampered_weights = tuple(
        AllocationWeight(
            item.instrument_id,
            item.weight + Decimal("0.01") if item.instrument_id == A else item.weight,
        )
        for item in result.target_weights
    )
    tampered = _recreate_result(result, target_weights=tampered_weights)
    report = IndependentRiskValidationEngine().validate(problem, tampered)
    assert report.decision is RiskDecision.REJECTED
    assert RiskValidationCode.SOLVER_WEIGHT_MISMATCH in report.failure_codes


def test_independent_risk_validation_rejects_snapshot_and_lineage_mismatch() -> None:
    problem = make_problem()
    result = make_optimization_result(problem)
    metadata = tuple(
        sorted(
            (
                key,
                "f" * 64 if key == "covariance_configuration_hash" else value,
            )
            for key, value in result.reproducibility_metadata
        )
    )
    tampered = _recreate_result(
        result,
        input_snapshot_id="f" * 64,
        reproducibility_metadata=metadata,
    )
    report = IndependentRiskValidationEngine().validate(problem, tampered)
    assert report.decision is RiskDecision.REJECTED
    assert RiskValidationCode.INPUT_SNAPSHOT_MISMATCH in report.failure_codes
    assert RiskValidationCode.REPRODUCIBILITY_METADATA_MISMATCH in report.failure_codes


def test_independent_risk_validation_handles_zero_volatility_explicitly() -> None:
    covariance = covariance_estimate()
    metrics = IndependentRiskValidationEngine()._independent_risk_metrics(
        covariance.covariance_matrix,
        covariance.instrument_ids,
        {A: Decimal(0), B: Decimal(0)},
        covariance.periods_per_year,
    )
    assert metrics.zero_volatility
    assert metrics.variance == 0
    assert metrics.volatility == 0
    assert metrics.marginal_contributions is None
    assert metrics.component_contributions is None


def test_risk_validation_configuration_rejects_nonfinite_tolerances() -> None:
    with pytest.raises(ValueError, match="relative_tolerance"):
        RiskValidationConfiguration(relative_tolerance=float("nan"))
    with pytest.raises(ValueError, match="absolute_tolerance"):
        RiskValidationConfiguration(absolute_tolerance=0)


def test_independent_risk_validation_rejects_expected_return_tampering() -> None:
    problem = make_problem()
    result = make_optimization_result(problem)
    tampered = _recreate_result(
        result,
        expected_return_per_period=result.expected_return_per_period + 0.01,
    )
    report = IndependentRiskValidationEngine().validate(problem, tampered)
    assert report.decision is RiskDecision.REJECTED
    assert RiskValidationCode.EXPECTED_RETURN_MISMATCH in report.failure_codes


def test_independent_risk_validation_rejects_transition_cost_tampering() -> None:
    problem = make_problem()
    result = make_optimization_result(problem)
    tampered_cost = replace(
        result.estimated_transition_cost,
        amount=Money(
            result.estimated_transition_cost.amount.amount + Decimal("1"),
            USDT,
        ),
        instrument_costs=(),
    )
    tampered = _recreate_result(result, estimated_transition_cost=tampered_cost)
    report = IndependentRiskValidationEngine().validate(problem, tampered)
    assert report.decision is RiskDecision.REJECTED
    assert RiskValidationCode.TRANSITION_COST_MISMATCH in report.failure_codes


def test_independent_risk_validation_rejects_nonlong_instrument_allocation() -> None:
    problem = make_problem()
    result = make_optimization_result(problem)
    tampered_weights = tuple(
        AllocationWeight(
            item.instrument_id,
            Decimal("0.001") if item.instrument_id == C else item.weight,
        )
        for item in result.target_weights
    )
    tampered = _recreate_result(result, target_weights=tampered_weights)
    report = IndependentRiskValidationEngine().validate(problem, tampered)
    assert report.decision is RiskDecision.REJECTED
    assert RiskValidationCode.INELIGIBLE_ALLOCATION in report.failure_codes


def test_independent_risk_validation_rejects_constraint_report_tampering() -> None:
    problem = make_problem()
    result = make_optimization_result(problem)
    tampered_report = replace(
        result.constraint_report,
        evaluated_at=TimestampNs(result.decision_timestamp.value - 1),
    )
    tampered = _recreate_result(result, constraint_report=tampered_report)
    report = IndependentRiskValidationEngine().validate(problem, tampered)
    assert report.decision is RiskDecision.REJECTED
    assert RiskValidationCode.CONSTRAINT_REPORT_MISMATCH in report.failure_codes


def test_risk_validation_report_rejects_content_tampering() -> None:
    problem = make_problem()
    result = make_optimization_result(problem)
    report = IndependentRiskValidationEngine().validate(problem, result)
    with pytest.raises(ValueError, match="ID does not match"):
        replace(report, diagnostics=("tampered validation diagnostic",))


def test_independent_risk_validation_rejects_unavailable_cost_configuration() -> None:
    original_problem = make_problem()
    result = make_optimization_result(original_problem)
    unavailable_problem = make_problem(unavailable_spread=True)
    report = IndependentRiskValidationEngine().validate(unavailable_problem, result)
    assert report.decision is RiskDecision.REJECTED
    assert RiskValidationCode.INPUT_SNAPSHOT_MISMATCH in report.failure_codes
    assert RiskValidationCode.COST_RECOMPUTATION_FAILURE in report.failure_codes


def test_independent_risk_validation_requires_original_covariance_input() -> None:
    problem = make_problem()
    result = make_optimization_result(problem)
    problem_without_covariance = OptimizationProblem.create(
        decision_timestamp=problem.decision_timestamp,
        portfolio_state=problem.portfolio_state,
        eligibility=problem.eligibility,
        alpha_estimates=problem.alpha_estimates,
        covariance_estimate=None,
        constraint_configuration=problem.constraint_configuration,
        liquidity_capacities=problem.liquidity_capacities,
        cost_model=problem.cost_model,
        risk_aversion=problem.risk_aversion,
        solver_configuration=problem.solver_configuration,
    )
    report = IndependentRiskValidationEngine().validate(problem_without_covariance, result)
    assert report.decision is RiskDecision.REJECTED
    assert RiskValidationCode.MISSING_COVARIANCE in report.failure_codes


def test_independent_risk_validation_rejects_objective_tampering() -> None:
    problem = make_problem()
    result = make_optimization_result(problem)
    tampered = _recreate_result(result, objective_value=result.objective_value + 0.01)
    report = IndependentRiskValidationEngine().validate(problem, tampered)
    assert report.decision is RiskDecision.REJECTED
    assert RiskValidationCode.OBJECTIVE_MISMATCH in report.failure_codes


def test_risk_validation_report_enforces_all_immutable_field_invariants() -> None:
    problem = make_problem()
    result = make_optimization_result(problem)
    report = IndependentRiskValidationEngine().validate(problem, result)
    assert report.decision is RiskDecision.APPROVED
    with pytest.raises(ValueError, match="identifiers must be lowercase SHA-256"):
        replace(report, optimization_id="invalid")
    with pytest.raises(ValueError, match="portfolio ID must be nonempty"):
        replace(report, portfolio_id="")
    with pytest.raises(ValueError, match="failure codes must be unique and ordered"):
        replace(
            report,
            failure_codes=(
                RiskValidationCode.REPRODUCIBILITY_METADATA_MISMATCH,
                RiskValidationCode.INPUT_SNAPSHOT_MISMATCH,
            ),
        )
    with pytest.raises(ValueError, match="diagnostics must be unique and ordered"):
        replace(report, diagnostics=("z-diagnostic", "a-diagnostic"))
    with pytest.raises(ValueError, match="metadata must be unique and ordered"):
        replace(report, reproducibility_metadata=(("z", "1"), ("a", "1")))
    with pytest.raises(ValueError, match="cannot contain failure codes"):
        replace(report, failure_codes=(RiskValidationCode.INVALID_ALPHA,))
    with pytest.raises(ValueError, match="requires complete recomputed evidence"):
        replace(report, risk_metrics=None)
    with pytest.raises(ValueError, match="requires an explicit failure code"):
        replace(report, decision=RiskDecision.REJECTED, failure_codes=())
    with pytest.raises(ValueError, match="expected return must be finite"):
        replace(report, expected_return_per_period=float("nan"))
    with pytest.raises(ValueError, match="turnover must be finite and nonnegative"):
        replace(report, turnover=Decimal("-1"))
    with pytest.raises(ValueError, match="risk metrics must be finite"):
        replace(report, risk_metrics=replace(report.risk_metrics, variance=float("nan")))
    with pytest.raises(ValueError, match="variance and volatility must be nonnegative"):
        replace(report, risk_metrics=replace(report.risk_metrics, variance=-1.0))
    with pytest.raises(ValueError, match="annualized volatility must be nonnegative"):
        replace(
            report,
            risk_metrics=replace(report.risk_metrics, annualized_volatility=-1.0),
        )
    with pytest.raises(ValueError, match="zero-volatility metrics"):
        replace(
            report,
            risk_metrics=replace(report.risk_metrics, zero_volatility=True),
        )
    with pytest.raises(ValueError, match="require risk contributions"):
        replace(
            report,
            risk_metrics=replace(
                report.risk_metrics,
                marginal_contributions=None,
                component_contributions=None,
                component_contribution_sum=None,
            ),
        )
    with pytest.raises(ValueError, match="dimensions differ"):
        replace(
            report,
            risk_metrics=replace(
                report.risk_metrics,
                component_contributions=(0.1,),
            ),
        )
    with pytest.raises(ValueError, match="must reconcile to volatility"):
        replace(
            report,
            risk_metrics=replace(
                report.risk_metrics,
                component_contribution_sum=(report.risk_metrics.component_contribution_sum + 1.0),
            ),
        )
    with pytest.raises(ValueError, match="contributions must be finite"):
        replace(
            report,
            risk_metrics=replace(
                report.risk_metrics,
                marginal_contributions=(float("nan"), 0.0),
            ),
        )
    non_satisfied = next(
        outcome for outcome in ConstraintOutcome if outcome is not ConstraintOutcome.SATISFIED
    )
    with pytest.raises(ValueError, match="requires a satisfied constraint report"):
        replace(
            report,
            constraint_report=replace(report.constraint_report, outcome=non_satisfied),
        )
    with pytest.raises(ValueError, match="policy version must be nonempty"):
        RiskValidationConfiguration(numerical_policy_version=" ")


def test_risk_validation_rejects_timestamp_portfolio_and_state_mismatch() -> None:
    problem = make_problem()
    result = make_optimization_result(problem)
    validator = IndependentRiskValidationEngine()
    timestamp_result = _recreate_result(
        result,
        decision_timestamp=TimestampNs(result.decision_timestamp.value + 1),
    )
    assert (
        RiskValidationCode.DECISION_TIMESTAMP_MISMATCH
        in validator.validate(problem, timestamp_result).failure_codes
    )
    portfolio_result = _recreate_result(result, portfolio_id="different-portfolio")
    assert (
        RiskValidationCode.PORTFOLIO_ID_MISMATCH
        in validator.validate(problem, portfolio_result).failure_codes
    )
    current_result = _recreate_result(
        result,
        current_weights=(AllocationWeight(A, Decimal("0.1")),),
    )
    assert (
        RiskValidationCode.CURRENT_WEIGHTS_MISMATCH
        in validator.validate(problem, current_result).failure_codes
    )


def test_risk_validation_rejects_universe_covariance_and_alpha_mismatch() -> None:
    problem = make_problem()
    result = make_optimization_result(problem)
    validator = IndependentRiskValidationEngine()
    missing_instrument = _recreate_result(
        result,
        target_weights=tuple(item for item in result.target_weights if item.instrument_id != D),
    )
    assert (
        RiskValidationCode.TARGET_UNIVERSE_MISMATCH
        in validator.validate(problem, missing_instrument).failure_codes
    )
    tampered_covariance = replace(
        result.covariance_metadata,
        configuration_hash="f" * 64,
    )
    covariance_result = _recreate_result(
        result,
        covariance_metadata=tampered_covariance,
    )
    assert (
        RiskValidationCode.COVARIANCE_METADATA_MISMATCH
        in validator.validate(problem, covariance_result).failure_codes
    )
    alpha_result = _recreate_result(result, alpha_estimate_ids=("f" * 64,))
    assert (
        RiskValidationCode.ALPHA_REFERENCE_MISMATCH
        in validator.validate(problem, alpha_result).failure_codes
    )


def test_independent_risk_validation_rejects_turnover_and_solver_objective_mismatch() -> None:
    problem = make_problem()
    result = make_optimization_result(problem)
    validator = IndependentRiskValidationEngine()
    turnover_result = _recreate_result(
        result,
        turnover=result.turnover + Decimal("0.01"),
    )
    assert (
        RiskValidationCode.TURNOVER_MISMATCH
        in validator.validate(problem, turnover_result).failure_codes
    )
    solver_result = replace(
        result.solver_result,
        objective_value=result.solver_result.objective_value + 0.01,
    )
    objective_result = _recreate_result(result, solver_result=solver_result)
    report = validator.validate(problem, objective_result)
    assert report.decision is RiskDecision.REJECTED
    assert RiskValidationCode.OBJECTIVE_MISMATCH in report.failure_codes


def test_independent_risk_validation_marks_missing_alpha_as_indeterminate_evidence() -> None:
    problem = make_problem()
    result = make_optimization_result(problem)
    missing_alpha_problem = OptimizationProblem.create(
        decision_timestamp=problem.decision_timestamp,
        portfolio_state=problem.portfolio_state,
        eligibility=problem.eligibility,
        alpha_estimates=(),
        covariance_estimate=problem.covariance_estimate,
        constraint_configuration=problem.constraint_configuration,
        liquidity_capacities=problem.liquidity_capacities,
        cost_model=problem.cost_model,
        risk_aversion=problem.risk_aversion,
        solver_configuration=problem.solver_configuration,
    )
    report = IndependentRiskValidationEngine().validate(missing_alpha_problem, result)
    assert report.decision is RiskDecision.REJECTED
    assert RiskValidationCode.INVALID_ALPHA in report.failure_codes
    assert RiskValidationCode.INPUT_SNAPSHOT_MISMATCH in report.failure_codes


@pytest.mark.parametrize(
    ("matrix", "weights", "message"),
    [
        (((1.0,),), {A: Decimal(1), B: Decimal(1)}, "dimensions or values are invalid"),
        (
            ((float("nan"), 0.0), (0.0, 1.0)),
            {A: Decimal(1), B: Decimal(1)},
            "dimensions or values are invalid",
        ),
        (((1.0, 0.5), (0.0, 1.0)), {A: Decimal(1), B: Decimal(1)}, "not symmetric"),
        (((1.0, 2.0), (2.0, 1.0)), {A: Decimal(1), B: Decimal(1)}, "not positive semidefinite"),
        (
            ((1.0, 0.0), (0.0, 1.0)),
            {A: Decimal("1e200"), B: Decimal("1e200")},
            "risk scale is non-finite",
        ),
        (((1.0, 0.0), (0.0, 1.0)), {A: Decimal("NaN"), B: Decimal(1)}, "weights must be finite"),
    ],
)
def test_independent_risk_calculation_rejects_invalid_numerical_inputs(
    matrix: tuple[tuple[float, ...], ...],
    weights: dict[object, Decimal],
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        IndependentRiskValidationEngine()._independent_risk_metrics(
            matrix,
            (A, B),
            weights,
            365,
        )


def test_risk_metric_reconciliation_checks_every_reported_component() -> None:
    problem = make_problem()
    result = make_optimization_result(problem)
    metrics = result.risk_metrics
    validator = IndependentRiskValidationEngine()
    assert not validator._risk_metrics_match(
        replace(metrics, variance=metrics.variance + 1.0), metrics
    )
    assert not validator._risk_metrics_match(
        replace(metrics, volatility=metrics.volatility + 1.0), metrics
    )
    assert not validator._risk_metrics_match(
        replace(metrics, zero_volatility=not metrics.zero_volatility), metrics
    )
    assert not validator._risk_metrics_match(
        replace(metrics, annualized_volatility=metrics.annualized_volatility + 1.0),
        metrics,
    )
    assert not validator._risk_metrics_match(
        replace(
            metrics,
            marginal_contributions=(
                metrics.marginal_contributions[0] + 1.0,
                *metrics.marginal_contributions[1:],
            ),
        ),
        metrics,
    )
    assert not validator._risk_metrics_match(
        replace(
            metrics,
            component_contributions=(
                metrics.component_contributions[0] + 1.0,
                *metrics.component_contributions[1:],
            ),
        ),
        metrics,
    )
    assert not validator._risk_metrics_match(
        replace(metrics, component_contribution_sum=metrics.component_contribution_sum + 1.0),
        metrics,
    )
    assert validator._optional_close(None, None)
    assert not validator._optional_close(None, 0.0)
    assert validator._tuple_close(None, None)
    assert not validator._tuple_close((1.0,), (1.0, 2.0))
    assert not validator._tuple_close((1.0,), (2.0,))


def test_independent_risk_validation_returns_indeterminate_when_covariance_is_absent() -> None:
    problem = make_problem()
    result = make_optimization_result(problem)
    problem_without_covariance = OptimizationProblem.create(
        decision_timestamp=problem.decision_timestamp,
        portfolio_state=problem.portfolio_state,
        eligibility=problem.eligibility,
        alpha_estimates=problem.alpha_estimates,
        covariance_estimate=None,
        constraint_configuration=problem.constraint_configuration,
        liquidity_capacities=problem.liquidity_capacities,
        cost_model=problem.cost_model,
        risk_aversion=problem.risk_aversion,
        solver_configuration=problem.solver_configuration,
    )
    matching_result = _recreate_result(
        result,
        input_snapshot_id=problem_without_covariance.input_snapshot_id,
    )
    report = IndependentRiskValidationEngine().validate(problem_without_covariance, matching_result)
    assert report.decision is RiskDecision.INDETERMINATE
    assert report.failure_codes == (RiskValidationCode.MISSING_COVARIANCE,)


def test_stage8_independently_recalculates_optimizer_constraints() -> None:
    problem = make_problem()
    result = OptimizationEngine().optimize(problem)
    assert isinstance(result, OptimizationResult)

    weights = {item.instrument_id: item.weight for item in result.target_weights}
    current = {item.instrument_id: item.weight for item in problem.portfolio_state.current_weights}
    gross = sum((abs(value) for value in weights.values()), Decimal(0))
    net = abs(sum(weights.values(), Decimal(0)))
    turnover = sum(
        (
            abs(weights.get(instrument_id, Decimal(0)) - current.get(instrument_id, Decimal(0)))
            for instrument_id in set(weights) | set(current)
        ),
        Decimal(0),
    )
    assert gross <= Decimal("0.9")
    assert net <= Decimal("0.9")
    group_exposure = abs(weights[A]) + abs(weights[B])
    assert group_exposure <= Decimal("0.9")
    assert turnover <= Decimal("1")
    assert max((abs(value) for value in weights.values()), default=Decimal(0)) <= Decimal("0.8")

    eligibility_by_id = {item.instrument_id: item for item in problem.eligibility}
    for instrument_id, item in eligibility_by_id.items():
        if not item.valid or item.signal_direction is not SignalDirection.LONG:
            assert weights[instrument_id] == 0
    assert (
        sum(
            1
            for instrument_id, item in eligibility_by_id.items()
            if item.valid
            and item.signal_direction is SignalDirection.LONG
            and weights[instrument_id] > 0
        )
        >= 2
    )

    capacities = {
        item.instrument_id: item.maximum_trade_notional.amount
        for item in problem.liquidity_capacities
    }
    for instrument_id in (A, B):
        trade_notional = abs(weights[instrument_id] - current.get(instrument_id, Decimal(0))) * (
            problem.portfolio_state.nav.amount
        )
        assert trade_notional <= min(Decimal("10000"), capacities[instrument_id])

    buy_notional = (
        sum(
            (
                max(
                    weights.get(instrument_id, Decimal(0))
                    - current.get(instrument_id, Decimal(0)),
                    Decimal(0),
                )
                for instrument_id in set(weights) | set(current)
            ),
            Decimal(0),
        )
        * problem.portfolio_state.nav.amount
    )
    sell_notional = (
        sum(
            (
                max(
                    current.get(instrument_id, Decimal(0))
                    - weights.get(instrument_id, Decimal(0)),
                    Decimal(0),
                )
                for instrument_id in set(weights) | set(current)
            ),
            Decimal(0),
        )
        * problem.portfolio_state.nav.amount
    )
    estimated_cost = result.estimated_transition_cost.amount.amount
    post_transition_cash = (
        problem.portfolio_state.available_cash.amount
        + sell_notional
        - buy_notional
        - estimated_cost
    )
    assert post_transition_cash >= Decimal(0)
    assert result.solver_result.status is SolverStatus.OPTIMAL
    assert result.constraint_report.outcome is ConstraintOutcome.SATISFIED
