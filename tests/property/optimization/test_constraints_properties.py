"""Property-based invariants for portfolio constraint evaluation."""

from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st

from momentum_research_lab.domain.enums import SignalDirection
from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import Currency, Money, TimestampNs
from momentum_research_lab.optimization.constraints import (
    AllocationWeight,
    ConstraintConfiguration,
    ConstraintEvaluationInput,
    InstrumentEligibility,
    PortfolioConstraintEvaluator,
    TurnoverConvention,
)

A = InstrumentId("BTCUSDT")
USDT = Currency("USDT")


@given(
    target=st.decimals(
        min_value=Decimal("0"),
        max_value=Decimal("1"),
        places=6,
        allow_nan=False,
        allow_infinity=False,
    ),
    current=st.decimals(
        min_value=Decimal("0"),
        max_value=Decimal("1"),
        places=6,
        allow_nan=False,
        allow_infinity=False,
    ),
)
def test_gross_l1_turnover_equals_absolute_weight_delta(
    target: Decimal, current: Decimal
) -> None:
    evaluator = PortfolioConstraintEvaluator(
        ConstraintConfiguration("property-v1", (), TurnoverConvention.GROSS_L1)
    )
    report = evaluator.evaluate(
        ConstraintEvaluationInput(
            TimestampNs(1),
            "property-snapshot",
            (AllocationWeight(A, target),),
            (AllocationWeight(A, current),),
            (InstrumentEligibility(A, True, SignalDirection.LONG),),
            Money(Decimal("1000"), USDT),
            Money(Decimal("1000"), USDT),
        )
    )
    assert report.turnover == abs(target - current)


@given(
    weights=st.lists(
        st.decimals(
            min_value=Decimal("0"),
            max_value=Decimal("1"),
            places=4,
            allow_nan=False,
            allow_infinity=False,
        ),
        min_size=1,
        max_size=8,
    )
)
def test_gross_exposure_is_nonnegative_and_at_least_net_exposure(
    weights: list[Decimal],
) -> None:
    instruments = tuple(InstrumentId(f"ASSET{i}") for i in range(len(weights)))
    allocations = tuple(
        AllocationWeight(instrument_id, value)
        for instrument_id, value in zip(instruments, weights, strict=True)
    )
    eligibilities = tuple(
        InstrumentEligibility(instrument_id, True, SignalDirection.LONG)
        for instrument_id in instruments
    )
    evaluator = PortfolioConstraintEvaluator(ConstraintConfiguration("property-v1", ()))
    report = evaluator.evaluate(
        ConstraintEvaluationInput(
            TimestampNs(1),
            "property-snapshot",
            allocations,
            (),
            eligibilities,
            Money(Decimal("1000"), USDT),
            Money(Decimal("1000"), USDT),
        )
    )
    assert report.gross_exposure >= 0
    assert report.gross_exposure >= abs(report.net_exposure)
