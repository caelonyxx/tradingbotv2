"""Adversarial and reference tests for the Stage 7.1 constraint evaluator."""

from decimal import Decimal

import pytest

from momentum_research_lab.domain.enums import SignalDirection
from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import Currency, Money, TimestampNs
from momentum_research_lab.optimization.constraints import (
    AllocationWeight,
    ConstraintCategory,
    ConstraintConfiguration,
    ConstraintEvaluationInput,
    ConstraintOutcome,
    ConstraintRule,
    ConstraintSeverity,
    ConstraintStatus,
    ConstraintUnit,
    InstrumentEligibility,
    InstrumentTransitionCost,
    LiquidityCapacity,
    PortfolioConstraintEvaluator,
    TransitionCostEstimate,
    TurnoverConvention,
    serialize_constraint_report,
)

USDT = Currency("USDT")
NOW = TimestampNs(1_000)
A = InstrumentId("BTCUSDT")
B = InstrumentId("ETHUSDT")
C = InstrumentId("SOLUSDT")


def long(instrument_id: InstrumentId) -> InstrumentEligibility:
    return InstrumentEligibility(instrument_id, True, SignalDirection.LONG)


def flat(instrument_id: InstrumentId) -> InstrumentEligibility:
    return InstrumentEligibility(instrument_id, True, SignalDirection.FLAT)


def invalid(instrument_id: InstrumentId) -> InstrumentEligibility:
    return InstrumentEligibility(instrument_id, False, None, "INVALID_FEATURE", "feature invalid")


def weight(instrument_id: InstrumentId, value: str) -> AllocationWeight:
    return AllocationWeight(instrument_id, Decimal(value))


def money(value: str) -> Money:
    return Money(Decimal(value), USDT)


def inputs(
    target: tuple[AllocationWeight, ...],
    eligibility: tuple[InstrumentEligibility, ...],
    current: tuple[AllocationWeight, ...] = (),
    cash: str = "1000",
    nav: str = "1000",
    capacities: tuple[LiquidityCapacity, ...] = (),
    cost: TransitionCostEstimate | None = None,
) -> ConstraintEvaluationInput:
    return ConstraintEvaluationInput(
        NOW, "snapshot-1", target, current, eligibility, money(nav), money(cash), capacities, cost
    )


def rule(
    constraint_id: str,
    category: ConstraintCategory,
    *,
    threshold: str | None = None,
    scope: tuple[InstrumentId, ...] = (),
    minimum: str | None = None,
    maximum: str | None = None,
    severity: ConstraintSeverity = ConstraintSeverity.HARD,
    enabled: bool = True,
) -> ConstraintRule:
    unit_by_category = {
        ConstraintCategory.INSTRUMENT_WEIGHT: ConstraintUnit.PORTFOLIO_WEIGHT,
        ConstraintCategory.GROSS_EXPOSURE: ConstraintUnit.PORTFOLIO_WEIGHT,
        ConstraintCategory.NET_EXPOSURE: ConstraintUnit.PORTFOLIO_WEIGHT,
        ConstraintCategory.GROUP_EXPOSURE: ConstraintUnit.PORTFOLIO_WEIGHT,
        ConstraintCategory.TURNOVER: ConstraintUnit.PORTFOLIO_WEIGHT,
        ConstraintCategory.FULLY_INVESTED: ConstraintUnit.PORTFOLIO_WEIGHT,
        ConstraintCategory.TRANSACTION_COST: ConstraintUnit.CURRENCY_AMOUNT,
        ConstraintCategory.INSTRUMENT_TRANSACTION_COST: ConstraintUnit.CURRENCY_AMOUNT,
        ConstraintCategory.LIQUIDITY: ConstraintUnit.CURRENCY_AMOUNT,
        ConstraintCategory.CASH_BALANCE: ConstraintUnit.CURRENCY_AMOUNT,
        ConstraintCategory.CASH_FEASIBILITY: ConstraintUnit.CURRENCY_AMOUNT,
        ConstraintCategory.MIN_POSITIONS: ConstraintUnit.COUNT,
    }
    unit = unit_by_category.get(category)
    return ConstraintRule(
        constraint_id,
        category,
        scope,
        None if threshold is None else Decimal(threshold),
        None if minimum is None else Decimal(minimum),
        None if maximum is None else Decimal(maximum),
        severity,
        enabled,
        unit=unit,
        currency=USDT if unit is ConstraintUnit.CURRENCY_AMOUNT else None,
    )


def evaluator(
    *rules: ConstraintRule,
    convention: TurnoverConvention = TurnoverConvention.GROSS_L1,
) -> PortfolioConstraintEvaluator:
    return PortfolioConstraintEvaluator(
        ConstraintConfiguration("risk-v1", tuple(rules), convention)
    )


def result(report, constraint_id: str):
    return next(item for item in report.results if item.constraint_id == constraint_id)


def test_stage_one_precedence_preserves_valid_long_and_zeros_flat_and_invalid() -> None:
    report = evaluator().evaluate(
        inputs((weight(A, "0.5"), weight(B, "0"), weight(C, "0")), (long(A), flat(B), invalid(C)))
    )
    assert report.outcome is ConstraintOutcome.SATISFIED
    assert result(report, f"ELIGIBILITY:{A}").status is ConstraintStatus.SATISFIED
    assert result(report, f"ELIGIBILITY:{B}").status is ConstraintStatus.SATISFIED
    assert result(report, f"ELIGIBILITY:{C}").status is ConstraintStatus.SATISFIED


def test_invalid_nonzero_allocation_is_fatal_but_valid_instrument_remains_evaluated() -> None:
    report = evaluator().evaluate(
        inputs((weight(A, "0.4"), weight(B, "0.1")), (long(A), invalid(B)))
    )
    assert report.outcome is ConstraintOutcome.VIOLATED
    assert result(report, f"ELIGIBILITY:{B}").severity is ConstraintSeverity.FATAL
    assert result(report, f"ELIGIBILITY:{A}").status is ConstraintStatus.SATISFIED


def test_missing_target_and_missing_eligibility_are_not_silently_defaulted() -> None:
    missing_weight = evaluator().evaluate(inputs((weight(A, "0.2"),), (long(A), flat(B))))
    missing_state = evaluator().evaluate(inputs((weight(A, "0.2"), weight(B, "0")), (long(A),)))
    assert missing_weight.outcome is ConstraintOutcome.MISSING_REQUIRED_INFORMATION
    assert missing_state.outcome is ConstraintOutcome.MISSING_REQUIRED_INFORMATION
    assert (
        result(missing_weight, f"ELIGIBILITY:{B}").status
        is ConstraintStatus.MISSING_REQUIRED_INFORMATION
    )
    assert (
        result(missing_state, f"ELIGIBILITY:{B}").status
        is ConstraintStatus.MISSING_REQUIRED_INFORMATION
    )


def test_no_valid_long_produces_explicit_no_allocation() -> None:
    report = evaluator().evaluate(inputs((weight(A, "0"), weight(B, "0")), (flat(A), invalid(B))))
    assert report.outcome is ConstraintOutcome.NO_ALLOCATION
    assert report.allocated_instruments == ()


def test_gross_net_group_and_instrument_bounds_are_checked() -> None:
    policy = evaluator(
        rule("gross", ConstraintCategory.GROSS_EXPOSURE, threshold="0.8"),
        rule("net", ConstraintCategory.NET_EXPOSURE, threshold="0.7"),
        rule("group", ConstraintCategory.GROUP_EXPOSURE, threshold="0.5", scope=(A, B)),
        rule("a-weight", ConstraintCategory.INSTRUMENT_WEIGHT, scope=(A,), maximum="0.4"),
    )
    report = policy.evaluate(inputs((weight(A, "0.5"), weight(B, "0.4")), (long(A), long(B))))
    assert result(report, "gross").violation_magnitude == Decimal("0.1")
    assert result(report, "net").violation_magnitude == Decimal("0.2")
    assert result(report, "group").violation_magnitude == Decimal("0.4")
    assert result(report, "a-weight").status is ConstraintStatus.VIOLATED
    assert report.outcome is ConstraintOutcome.VIOLATED


def test_long_only_and_minimum_cash_use_correct_inequality_direction() -> None:
    report = evaluator(
        rule("long-only", ConstraintCategory.LONG_ONLY),
        rule("cash", ConstraintCategory.CASH_BALANCE, threshold="100"),
    ).evaluate(inputs((weight(A, "-0.2"),), (long(A),), cash="50"))
    assert result(report, "long-only").status is ConstraintStatus.VIOLATED
    assert result(report, "cash").violation_magnitude == Decimal("50")


def test_turnover_conventions_are_explicit_and_consistent() -> None:
    current = (weight(A, "0.6"), weight(B, "0.4"))
    target = (weight(A, "0.4"), weight(B, "0.6"))
    gross = evaluator(rule("turnover", ConstraintCategory.TURNOVER, threshold="0.3")).evaluate(
        inputs(target, (long(A), long(B)), current)
    )
    half = evaluator(
        rule("turnover", ConstraintCategory.TURNOVER, threshold="0.15"),
        convention=TurnoverConvention.ONE_WAY_HALF_L1,
    ).evaluate(inputs(target, (long(A), long(B)), current))
    assert gross.turnover == Decimal("0.4")
    assert half.turnover == Decimal("0.2")
    assert result(gross, "turnover").status is ConstraintStatus.VIOLATED
    assert result(half, "turnover").status is ConstraintStatus.VIOLATED


def test_liquidity_uses_explicit_capacity_and_trade_notional() -> None:
    policy = evaluator(rule("liquidity", ConstraintCategory.LIQUIDITY, threshold="200", scope=(A,)))
    report = policy.evaluate(
        inputs(
            (weight(A, "0.3"),),
            (long(A),),
            capacities=(
                LiquidityCapacity(
                    A,
                    money("250"),
                    Decimal("0.1"),
                    "20d",
                    NOW,
                    "daily-liquidity-fixture",
                    NOW,
                    "a" * 64,
                ),
            ),
        )
    )
    assert result(report, "liquidity").status is ConstraintStatus.VIOLATED
    assert result(report, "liquidity").violation_magnitude == Decimal("100")


def test_missing_liquidity_and_cost_information_fail_closed() -> None:
    report = evaluator(
        rule("liquidity", ConstraintCategory.LIQUIDITY, threshold="200", scope=(A,)),
        rule("cost", ConstraintCategory.TRANSACTION_COST, threshold="10"),
        rule("cash-feasibility", ConstraintCategory.CASH_FEASIBILITY, threshold="0"),
    ).evaluate(inputs((weight(A, "0.2"),), (long(A),)))
    assert result(report, "liquidity").status is ConstraintStatus.MISSING_REQUIRED_INFORMATION
    assert result(report, "cost").status is ConstraintStatus.MISSING_REQUIRED_INFORMATION
    cash_feasibility_result = result(report, "cash-feasibility")
    assert cash_feasibility_result.status is ConstraintStatus.MISSING_REQUIRED_INFORMATION
    assert report.outcome is ConstraintOutcome.MISSING_REQUIRED_INFORMATION


def test_cash_feasibility_uses_available_cash_sales_and_estimated_costs() -> None:
    report = evaluator(
        rule("cash-feasibility", ConstraintCategory.CASH_FEASIBILITY, threshold="0")
    ).evaluate(
        inputs(
            (weight(A, "0.8"),),
            (long(A),),
            cash="100",
            nav="1000",
            cost=TransitionCostEstimate(money("10"), "COST", "1.0", "BASELINE", "a" * 64),
        )
    )
    assert result(report, "cash-feasibility").status is ConstraintStatus.VIOLATED
    assert result(report, "cash-feasibility").violation_magnitude == Decimal("710")


def test_preflight_detects_minimum_weight_and_diversification_infeasibility() -> None:
    policy = evaluator(
        rule("a-min", ConstraintCategory.INSTRUMENT_WEIGHT, scope=(A,), minimum="0.6"),
        rule("b-min", ConstraintCategory.INSTRUMENT_WEIGHT, scope=(B,), minimum="0.5"),
        rule("gross", ConstraintCategory.GROSS_EXPOSURE, threshold="1"),
        rule("min-count", ConstraintCategory.MIN_POSITIONS, threshold="3"),
    )
    report = policy.evaluate(inputs((weight(A, "0.6"), weight(B, "0.4")), (long(A), long(B))))
    assert report.outcome is ConstraintOutcome.INFEASIBLE
    assert {item.code for item in report.infeasibility.issues} == {
        "MINIMUM_WEIGHTS_EXCEED_GROSS_CAP",
        "INSUFFICIENT_ELIGIBLE_INSTRUMENTS",
    }


def test_minimum_positions_counts_only_valid_long_allocations() -> None:
    report = evaluator(rule("min-count", ConstraintCategory.MIN_POSITIONS, threshold="2")).evaluate(
        inputs((weight(A, "0.5"), weight(B, "0.5")), (long(A), invalid(B)))
    )
    assert result(report, "min-count").measured_value == Decimal(1)
    assert result(report, "min-count").status is ConstraintStatus.VIOLATED


def test_fully_invested_uses_configured_target_and_tolerance() -> None:
    report = evaluator(rule("fully", ConstraintCategory.FULLY_INVESTED, threshold="1")).evaluate(
        inputs((weight(A, "0.999"),), (long(A),))
    )
    assert result(report, "fully").status is ConstraintStatus.VIOLATED


def test_disabled_rule_is_not_applicable_and_warning_does_not_approve_hard_violation() -> None:
    report = evaluator(
        rule(
            "warning",
            ConstraintCategory.GROSS_EXPOSURE,
            threshold="0.1",
            severity=ConstraintSeverity.WARNING,
        ),
        rule("disabled", ConstraintCategory.NET_EXPOSURE, threshold="0.1", enabled=False),
    ).evaluate(inputs((weight(A, "0.5"),), (long(A),)))
    assert result(report, "warning").status is ConstraintStatus.VIOLATED
    assert result(report, "disabled").status is ConstraintStatus.NOT_APPLICABLE
    assert report.outcome is ConstraintOutcome.SATISFIED


def test_transaction_cost_limit_uses_stage_six_estimate() -> None:
    report = evaluator(rule("cost", ConstraintCategory.TRANSACTION_COST, threshold="5")).evaluate(
        inputs(
            (weight(A, "0.5"),),
            (long(A),),
            cost=TransitionCostEstimate(money("8"), "COST", "1.0", "BASELINE", "a" * 64),
        )
    )
    assert result(report, "cost").violation_magnitude == Decimal("3")


def test_rule_and_input_validation_reject_conflicting_or_invalid_data() -> None:
    with pytest.raises(ValueError, match="minimum constraint weight"):
        rule("bad", ConstraintCategory.INSTRUMENT_WEIGHT, scope=(A,), minimum="0.8", maximum="0.2")
    with pytest.raises(ValueError, match="unique"):
        ConstraintConfiguration(
            "v1",
            (rule("x", ConstraintCategory.GROSS_EXPOSURE, threshold="1"),) * 2,
        )
    with pytest.raises(ValueError, match="integer"):
        rule("count", ConstraintCategory.MIN_POSITIONS, threshold="1.5")
    with pytest.raises(ValueError, match="long-only rule"):
        rule("long-only", ConstraintCategory.LONG_ONLY, threshold="0")
    with pytest.raises(ValueError, match="NAV must be positive"):
        inputs((weight(A, "0.2"),), (long(A),), nav="0")
    with pytest.raises(ValueError, match="currencies must match"):
        ConstraintEvaluationInput(
            NOW,
            "snapshot-1",
            (weight(A, "0.2"),),
            (),
            (long(A),),
            money("100"),
            Money(Decimal("10"), Currency("USD")),
        )


def test_evaluation_is_deterministic_under_input_permutation() -> None:
    policy = evaluator(rule("gross", ConstraintCategory.GROSS_EXPOSURE, threshold="1"))
    first = policy.evaluate(inputs((weight(B, "0.2"), weight(A, "0.3")), (long(B), long(A))))
    second = policy.evaluate(inputs((weight(A, "0.3"), weight(B, "0.2")), (long(A), long(B))))
    assert first == second


def test_constraint_report_serialization_is_canonical_and_repeatable() -> None:
    import json

    policy = evaluator(rule("gross", ConstraintCategory.GROSS_EXPOSURE, threshold="0.8"))
    report = policy.evaluate(inputs((weight(A, "0.5"),), (long(A),)))
    first = serialize_constraint_report(report)
    second = serialize_constraint_report(report)
    assert first == second
    decoded = json.loads(first)
    assert decoded["outcome"] == "SATISFIED"
    assert decoded["input_snapshot_id"] == "snapshot-1"
    assert decoded["configuration"]["rules"][0]["definition"] == "sum_i(abs(w_i)) <= threshold"
    assert decoded["evaluation_input"]["eligibility"][0]["instrument_id"] == "BTCUSDT"
    assert decoded["configuration"]["rules"][0]["definition"] == "sum_i(abs(w_i)) <= threshold"


def test_invalid_and_flat_instruments_are_not_blocked_by_minimum_weight_rules() -> None:
    report = evaluator(
        rule("flat-min", ConstraintCategory.INSTRUMENT_WEIGHT, scope=(B,), minimum="0.2"),
        rule("invalid-min", ConstraintCategory.INSTRUMENT_WEIGHT, scope=(C,), minimum="0.3"),
    ).evaluate(
        inputs(
            (weight(A, "0.5"), weight(B, "0"), weight(C, "0")),
            (long(A), flat(B), invalid(C)),
        )
    )
    assert result(report, "flat-min").status is ConstraintStatus.NOT_APPLICABLE
    assert result(report, "invalid-min").status is ConstraintStatus.NOT_APPLICABLE
    assert report.outcome is ConstraintOutcome.SATISFIED


def test_minimum_diversification_is_not_applicable_when_no_valid_long_exists() -> None:
    report = evaluator(rule("minimum", ConstraintCategory.MIN_POSITIONS, threshold="2")).evaluate(
        inputs((weight(A, "0"),), (flat(A),))
    )
    assert report.outcome is ConstraintOutcome.NO_ALLOCATION
    assert result(report, "minimum").status is ConstraintStatus.NOT_APPLICABLE


def test_liquidity_capacity_cannot_use_future_observations() -> None:
    with pytest.raises(ValueError, match="not logically available"):
        inputs(
            (weight(A, "0.2"),),
            (long(A),),
            capacities=(
                LiquidityCapacity(
                    A,
                    money("500"),
                    Decimal("0.1"),
                    "20d",
                    TimestampNs(1_001),
                    "future",
                    TimestampNs(1_001),
                    "b" * 64,
                ),
            ),
        )


def test_liquidity_capacity_must_be_logically_available_by_decision_time() -> None:
    with pytest.raises(ValueError, match="not logically available"):
        inputs(
            (weight(A, "0.2"),),
            (long(A),),
            capacities=(
                LiquidityCapacity(
                    A,
                    money("250"),
                    Decimal("0.1"),
                    "20d",
                    NOW,
                    "late-arriving-source",
                    TimestampNs(1_001),
                    "c" * 64,
                ),
            ),
        )


def test_liquidity_capacity_requires_availability_not_before_observation() -> None:
    with pytest.raises(ValueError, match="cannot precede its observation"):
        LiquidityCapacity(
            A,
            money("250"),
            Decimal("0.1"),
            "20d",
            TimestampNs(1_001),
            "invalid-time-order",
            NOW,
            "d" * 64,
        )


def test_liquidity_capacity_requires_content_addressed_source_revision() -> None:
    with pytest.raises(ValueError, match="lowercase SHA-256"):
        LiquidityCapacity(
            A,
            money("250"),
            Decimal("0.1"),
            "20d",
            NOW,
            "missing-revision-integrity",
            NOW,
            "not-a-revision-hash",
        )


def test_constraint_rules_reject_wrong_dimensions() -> None:
    with pytest.raises(ValueError, match="requires unit PORTFOLIO_WEIGHT"):
        ConstraintRule(
            "wrong-unit-weight",
            ConstraintCategory.GROSS_EXPOSURE,
            threshold=Decimal("1"),
            unit=ConstraintUnit.COUNT,
        )


def test_constraint_rules_reject_missing_dimensions() -> None:
    with pytest.raises(ValueError, match="requires unit PORTFOLIO_WEIGHT"):
        ConstraintRule(
            "untyped-weight",
            ConstraintCategory.GROSS_EXPOSURE,
            threshold=Decimal("1"),
        )


def test_constraint_rules_reject_missing_currency() -> None:
    with pytest.raises(ValueError, match="requires an explicit currency"):
        ConstraintRule(
            "untyped-cash",
            ConstraintCategory.CASH_BALANCE,
            threshold=Decimal("100"),
            unit=ConstraintUnit.CURRENCY_AMOUNT,
        )
    with pytest.raises(ValueError, match="must not specify a currency"):
        ConstraintRule(
            "weight-with-currency",
            ConstraintCategory.GROSS_EXPOSURE,
            threshold=Decimal("1"),
            unit=ConstraintUnit.PORTFOLIO_WEIGHT,
            currency=USDT,
        )


def test_monetary_constraint_currency_must_match_account_nav() -> None:
    usd_rule = ConstraintRule(
        "usd-cash",
        ConstraintCategory.CASH_BALANCE,
        threshold=Decimal("100"),
        unit=ConstraintUnit.CURRENCY_AMOUNT,
        currency=Currency("USD"),
    )
    with pytest.raises(ValueError, match="currency does not match NAV currency"):
        evaluator(usd_rule).evaluate(inputs((weight(A, "0.2"),), (long(A),)))


def test_preflight_detects_conflicting_bounds_across_separate_rules() -> None:
    report = evaluator(
        rule("a-min", ConstraintCategory.INSTRUMENT_WEIGHT, scope=(A,), minimum="0.6"),
        rule("a-max", ConstraintCategory.INSTRUMENT_WEIGHT, scope=(A,), maximum="0.4"),
    ).evaluate(inputs((weight(A, "0.5"),), (long(A),)))
    assert report.outcome is ConstraintOutcome.INFEASIBLE
    assert report.infeasibility.issues[0].code == "CONFLICTING_INSTRUMENT_BOUNDS"


def test_preflight_detects_conflicting_fully_invested_targets() -> None:
    report = evaluator(
        rule("fully-a", ConstraintCategory.FULLY_INVESTED, threshold="0.8"),
        rule("fully-b", ConstraintCategory.FULLY_INVESTED, threshold="1"),
    ).evaluate(inputs((weight(A, "0.8"),), (long(A),)))
    assert report.outcome is ConstraintOutcome.INFEASIBLE
    assert any(
        issue.code == "CONFLICTING_FULLY_INVESTED_TARGETS" for issue in report.infeasibility.issues
    )


def test_no_allocation_is_explicit_without_unneeded_cost_estimates() -> None:
    report = evaluator(
        rule("cost", ConstraintCategory.TRANSACTION_COST, threshold="10"),
        rule("liquidity", ConstraintCategory.LIQUIDITY, threshold="100", scope=(A,)),
    ).evaluate(inputs((weight(A, "0"),), (flat(A),)))
    assert report.outcome is ConstraintOutcome.NO_ALLOCATION


def test_leveraged_weight_is_evaluated_by_configured_gross_exposure() -> None:
    report = evaluator(rule("gross", ConstraintCategory.GROSS_EXPOSURE, threshold="1.2")).evaluate(
        inputs((weight(A, "1.5"),), (long(A),))
    )
    assert report.gross_exposure == Decimal("1.5")
    assert result(report, "gross").violation_magnitude == Decimal("0.3")


def test_asset_specific_transaction_cost_limits_are_enforced() -> None:
    estimate = TransitionCostEstimate(
        money("8"),
        "COST",
        "1.0",
        "BASELINE",
        "a" * 64,
        (InstrumentTransitionCost(A, money("5")), InstrumentTransitionCost(B, money("3"))),
    )
    report = evaluator(
        rule(
            "asset-cost",
            ConstraintCategory.INSTRUMENT_TRANSACTION_COST,
            threshold="4",
            scope=(A,),
        )
    ).evaluate(inputs((weight(A, "0.5"),), (long(A),), cost=estimate))
    assert result(report, "asset-cost").violation_magnitude == Decimal("1")


def test_asset_specific_cost_missing_or_nonreconciling_estimates_fail_closed() -> None:
    missing = TransitionCostEstimate(
        money("8"),
        "COST",
        "1.0",
        "BASELINE",
        "a" * 64,
        (InstrumentTransitionCost(B, money("8")),),
    )
    report = evaluator(
        rule(
            "asset-cost",
            ConstraintCategory.INSTRUMENT_TRANSACTION_COST,
            threshold="4",
            scope=(A,),
        )
    ).evaluate(inputs((weight(A, "0.5"),), (long(A),), cost=missing))
    assert result(report, "asset-cost").status is ConstraintStatus.MISSING_REQUIRED_INFORMATION
    with pytest.raises(ValueError, match="reconcile to total estimate"):
        TransitionCostEstimate(
            money("8"),
            "COST",
            "1.0",
            "BASELINE",
            "a" * 64,
            (InstrumentTransitionCost(A, money("5")),),
        )
