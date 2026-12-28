"""Portfolio state snapshots only; no valuation or booking algorithms."""

from dataclasses import dataclass
from decimal import Decimal

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import Currency, Money, Price, TimestampNs


@dataclass(frozen=True, slots=True)
class CashBalance:
    currency: Currency
    available_amount: Money
    reserved_amount: Money

    def __post_init__(self) -> None:
        if (
            self.available_amount.currency != self.currency
            or self.reserved_amount.currency != self.currency
        ):
            raise ValueError("cash amounts must use the declared currency")
        if self.available_amount.amount < 0 or self.reserved_amount.amount < 0:
            raise ValueError("cash balances must be nonnegative")


@dataclass(frozen=True, slots=True)
class Position:
    instrument_id: InstrumentId
    quantity: Decimal
    average_entry_price: Price | None
    market_value: Money
    realized_pnl: Money
    unrealized_pnl: Money

    def __post_init__(self) -> None:
        if not self.quantity.is_finite():
            raise ValueError("position quantity must be finite")
        currencies = {
            self.market_value.currency,
            self.realized_pnl.currency,
            self.unrealized_pnl.currency,
        }
        if len(currencies) != 1:
            raise ValueError("position monetary values must use one currency")
        if self.quantity != 0 and self.average_entry_price is None:
            raise ValueError("nonzero position requires average entry price")


@dataclass(frozen=True, slots=True)
class PortfolioSnapshot:
    portfolio_id: str
    timestamp_ns: TimestampNs
    cash_balances: tuple[CashBalance, ...]
    positions: tuple[Position, ...]
    net_asset_value: Money
    gross_exposure: Decimal
    net_exposure: Decimal
    reporting_currency: Currency

    def __post_init__(self) -> None:
        if not self.portfolio_id.strip():
            raise ValueError("portfolio id must be nonempty")
        if self.net_asset_value.currency != self.reporting_currency:
            raise ValueError("NAV currency must match reporting currency")
        if any(not x.is_finite() for x in (self.gross_exposure, self.net_exposure)):
            raise ValueError("exposure values must be finite")
        if self.gross_exposure < 0:
            raise ValueError("gross exposure must be nonnegative")
        if len({x.currency for x in self.cash_balances}) != len(self.cash_balances):
            raise ValueError("cash currencies must be unique")
        if len({x.instrument_id for x in self.positions}) != len(self.positions):
            raise ValueError("position instrument identifiers must be unique")
