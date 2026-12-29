"""Authoritative internal position state; public snapshots adapt Stage 2 records."""

from dataclasses import dataclass
from decimal import Decimal, localcontext

from momentum_research_lab.domain.identifiers import InstrumentId, VenueId
from momentum_research_lab.domain.primitives import Currency, Price


@dataclass(frozen=True, slots=True)
class PositionState:
    instrument_id: InstrumentId
    venue_id: VenueId
    base_currency: Currency
    quote_currency: Currency
    quantity: Decimal = Decimal(0)
    cost_basis: Decimal = Decimal(0)
    realized_pnl: Decimal = Decimal(0)
    market_price: Price | None = None
    valuation_timestamp_ns: int | None = None
    valuation_status: str = "UNVALUED"

    def __post_init__(self) -> None:
        decimal_values = (self.quantity, self.cost_basis, self.realized_pnl)
        if not all(isinstance(value, Decimal) for value in decimal_values):
            raise TypeError("position accounting values must use Decimal")
        if self.base_currency == self.quote_currency:
            raise ValueError("base and quote currencies must differ")
        if any(not x.is_finite() or x < 0 for x in (self.quantity, self.cost_basis)):
            raise ValueError("position quantity and cost basis must be finite and nonnegative")
        if not self.realized_pnl.is_finite():
            raise ValueError("realized PnL must be finite")
        if self.quantity == 0 and self.cost_basis != 0:
            raise ValueError("zero-quantity position must have zero cost basis")
        if self.quantity > 0 and self.cost_basis < 0:
            raise ValueError("nonzero position cannot have negative cost basis")
        if self.valuation_timestamp_ns is not None and self.valuation_timestamp_ns < 0:
            raise ValueError("valuation timestamp must be nonnegative")
        if not self.valuation_status.strip():
            raise ValueError("valuation status must be nonempty")

    @property
    def average_entry_cost(self) -> Decimal | None:
        if self.quantity == 0:
            return None
        with localcontext() as ctx:
            ctx.prec = 34
            return self.cost_basis / self.quantity

    @property
    def market_value(self) -> Decimal | None:
        if self.market_price is None:
            return None
        with localcontext() as ctx:
            ctx.prec = 34
            return self.quantity * self.market_price.amount

    @property
    def unrealized_pnl(self) -> Decimal | None:
        value = self.market_value
        if value is None:
            return None
        with localcontext() as ctx:
            ctx.prec = 34
            return value - self.cost_basis
