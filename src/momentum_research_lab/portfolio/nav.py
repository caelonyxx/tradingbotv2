"""NAV and exposure calculations from actual cash and inventory only."""

from dataclasses import dataclass
from decimal import Decimal, localcontext

from momentum_research_lab.domain.primitives import Money
from momentum_research_lab.portfolio.cash import CashState
from momentum_research_lab.portfolio.errors import ValuationError
from momentum_research_lab.portfolio.positions import PositionState


@dataclass(frozen=True, slots=True)
class NavResult:
    nav: Money
    inventory_value: Decimal
    gross_exposure: Decimal | None
    net_exposure: Decimal | None
    cash_exposure: Decimal | None


def calculate_nav(cash: CashState, positions: tuple[PositionState, ...]) -> NavResult:
    with localcontext() as ctx:
        ctx.prec = 34
        values: list[Decimal] = []
        for position in positions:
            if position.quote_currency != cash.currency:
                raise ValuationError("cross-currency position is not supported")
            valid_status = position.valuation_status in {"VALID", "STALE_INDICATIVE"}
            if position.quantity and (position.market_price is None or not valid_status):
                raise ValuationError(f"position {position.instrument_id} has no valid valuation")
            values.append(position.market_value or Decimal(0))
        inventory_value = sum(values, Decimal(0))
        nav = cash.total + inventory_value
        if nav < 0:
            raise ValuationError("NAV cannot be negative")
        if nav == 0:
            return NavResult(Money(nav, cash.currency), inventory_value, None, None, None)
        gross = sum((abs(value) for value in values), Decimal(0)) / nav
        net = sum(values, Decimal(0)) / nav
        cash_exposure = cash.total / nav
        return NavResult(Money(nav, cash.currency), inventory_value, gross, net, cash_exposure)
