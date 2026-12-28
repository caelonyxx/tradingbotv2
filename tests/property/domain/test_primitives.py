from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st

from momentum_research_lab.domain.primitives import (
    BasisPoints,
    PortfolioWeight,
    TimestampNs,
)


@given(st.integers(min_value=0, max_value=10**12))
def test_timestamp_round_trip_integer(value: int) -> None:
    assert TimestampNs(value).value == value


@given(
    st.decimals(
        min_value=Decimal("0"),
        max_value=Decimal("100000"),
        allow_nan=False,
        allow_infinity=False,
        places=4,
    )
)
def test_basis_points_conversion_is_nonnegative(value: Decimal) -> None:
    assert BasisPoints(value).as_rate() >= 0


@given(
    st.decimals(
        min_value=Decimal("-1"),
        max_value=Decimal("1"),
        allow_nan=False,
        allow_infinity=False,
        places=4,
    )
)
def test_portfolio_weight_preserves_exact_decimal(value: Decimal) -> None:
    assert PortfolioWeight(value).value == value
