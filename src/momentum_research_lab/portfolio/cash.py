"""Single-currency cash state and conservation helpers."""

from dataclasses import dataclass
from decimal import Decimal

from momentum_research_lab.domain.primitives import Currency, Money


@dataclass(frozen=True, slots=True)
class CashState:
    currency: Currency
    available: Decimal
    reserved: Decimal = Decimal(0)

    def __post_init__(self) -> None:
        if any(not x.is_finite() or x < 0 for x in (self.available, self.reserved)):
            raise ValueError("cash balances must be finite and nonnegative")

    @property
    def total(self) -> Decimal:
        return self.available + self.reserved

    def as_domain_balance(self):
        from momentum_research_lab.domain.portfolio import CashBalance

        return CashBalance(
            self.currency,
            Money(self.available, self.currency),
            Money(self.reserved, self.currency),
        )
