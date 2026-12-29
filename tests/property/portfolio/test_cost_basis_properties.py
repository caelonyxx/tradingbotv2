from decimal import Decimal, localcontext

from hypothesis import given
from hypothesis import strategies as st

from momentum_research_lab.portfolio.cost_basis import purchase_cost_basis, sale_cost_basis


positive_amounts = st.decimals(
    min_value=Decimal("0.0001"),
    max_value=Decimal("1000000"),
    places=4,
    allow_nan=False,
    allow_infinity=False,
)
nonnegative_amounts = st.decimals(
    min_value=Decimal("0"),
    max_value=Decimal("1000000"),
    places=4,
    allow_nan=False,
    allow_infinity=False,
)


@given(quantity=positive_amounts, price=positive_amounts, fee=nonnegative_amounts)
def test_purchase_cost_basis_is_quantity_and_fee_conserving(
    quantity: Decimal, price: Decimal, fee: Decimal
) -> None:
    result = purchase_cost_basis(Decimal(0), Decimal(0), quantity, price, fee)
    assert result.quantity == quantity
    assert result.cost_basis == quantity * price + fee
    with localcontext() as ctx:
        ctx.prec = 34
        assert result.average_cost == result.cost_basis / quantity
    assert result.realized_pnl_delta == 0


@given(
    old_quantity=positive_amounts,
    sold_fraction=st.decimals(
        min_value=Decimal("0.0001"), max_value=Decimal("0.9999"), places=4
    ),
    old_cost_basis=nonnegative_amounts,
    price=positive_amounts,
    fee=nonnegative_amounts,
)
def test_partial_sale_preserves_quantity_and_cost_basis(
    old_quantity: Decimal,
    sold_fraction: Decimal,
    old_cost_basis: Decimal,
    price: Decimal,
    fee: Decimal,
) -> None:
    with localcontext() as ctx:
        ctx.prec = 34
        quantity = old_quantity * sold_fraction
        if quantity == 0 or quantity >= old_quantity:
            return
        result = sale_cost_basis(old_quantity, old_cost_basis, quantity, price, fee)
        assert result.quantity + quantity == old_quantity
        assert result.cost_basis >= 0
        assert result.cost_basis <= old_cost_basis
        allocated = old_cost_basis - result.cost_basis
        assert result.realized_pnl_delta == quantity * price - fee - allocated
