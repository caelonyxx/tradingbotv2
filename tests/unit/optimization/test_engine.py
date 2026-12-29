"""End-to-end constrained optimizer tests against accepted Stage 5/6 contracts."""

from __future__ import annotations

from dataclasses import dataclass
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
from momentum_research_lab.optimization.alpha import AlphaEstimate
from momentum_research_lab.optimization.constraints import (
    ConstraintCategory,
    ConstraintConfiguration,
    ConstraintRule,
    InstrumentEligibility,
    LiquidityCapacity,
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
    OptimizationFailure,
    OptimizationFailureCode,
    OptimizationNoAllocation,
    OptimizationResult,
)
from momentum_research_lab.optimization.returns import ReturnConvention, ReturnObservation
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
            UnavailableSpreadModel()
            if unavailable_spread
            else ZeroPriceAdjustment("ZERO_SPREAD")
        ),
        market_impact_model=ZeroPriceAdjustment("ZERO_IMPACT"),
        model_id="STAGE6_COSTS",
        model_version="1.0.0",
        scenario_id="BASELINE",
        scenario_configuration_hash=HASH_A,
    )
    if unavailable_spread:
        references = (
            InstrumentReferencePrice(
                A, Price(Decimal("100")), USDT,
                TimestampNs(DECISION.value - 2), TimestampNs(DECISION.value - 1), HASH_B
            ),
            InstrumentReferencePrice(
                B, Price(Decimal("100")), USDT,
                TimestampNs(DECISION.value - 2), TimestampNs(DECISION.value - 1), HASH_C
            ),
        )
    else:
        references = (
            InstrumentReferencePrice(
                A, Price(Decimal("100")), USDT,
                TimestampNs(DECISION.value - 2), TimestampNs(DECISION.value - 1), HASH_B
            ),
            InstrumentReferencePrice(
                B, Price(Decimal("100")), USDT,
                TimestampNs(DECISION.value - 2), TimestampNs(DECISION.value - 1), HASH_C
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
            A, True, SignalDirection.LONG,
            source_decision_id=HASH_A, source_feature_result_id=HASH_B
        ),
        InstrumentEligibility(
            B, True, SignalDirection.LONG,
            source_decision_id=HASH_C, source_feature_result_id=HASH_D
        ),
        InstrumentEligibility(C, False, None, "INVALID_FEATURE", "invalid feature data"),
        InstrumentEligibility(
            D, True, SignalDirection.FLAT,
            source_decision_id=HASH_E, source_feature_result_id=HASH_F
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
            (alpha_estimate(A, 0.002), alpha_estimate(B, 0.001))
            if alpha is None
            else alpha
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

def test_fractional_minimum_positions_rounds_up_without_relaxation() -> None:
    configuration = constraint_configuration(minimum_positions=2)
    rules = tuple(
        ConstraintRule(
            rule.constraint_id,
            rule.category,
            scope=rule.scope,
            threshold=(
                Decimal("2.5")
                if rule.category is ConstraintCategory.MIN_POSITIONS
                else rule.threshold
            ),
            minimum=rule.minimum,
            maximum=rule.maximum,
            severity=rule.severity,
            enabled=rule.enabled,
            definition=rule.definition,
        )
        for rule in configuration.rules
    )
    problem = make_problem(rules=ConstraintConfiguration("fractional-minimum-v1", rules))
    result = OptimizationEngine().optimize(problem)
    assert isinstance(result, OptimizationFailure)
    assert result.code is OptimizationFailureCode.INFEASIBLE

