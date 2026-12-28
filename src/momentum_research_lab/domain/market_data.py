"""Canonical completed-bar market data records."""

from dataclasses import dataclass
from decimal import Decimal

from momentum_research_lab.domain.enums import MarketDataInterval
from momentum_research_lab.domain.identifiers import InstrumentId, SourceId, VenueId
from momentum_research_lab.domain.primitives import Price, Quantity, TimestampNs


@dataclass(frozen=True, slots=True)
class DailyBar:
    instrument_id: InstrumentId
    venue_id: VenueId
    interval: MarketDataInterval
    bar_start_ns: TimestampNs
    bar_end_ns: TimestampNs
    available_at_ns: TimestampNs
    open: Price
    high: Price
    low: Price
    close: Price
    base_volume: Quantity
    source_id: SourceId
    revision_id: str
    quote_volume: Decimal | None = None
    trade_count: int | None = None
    source_row: int | None = None

    def __post_init__(self) -> None:
        if self.bar_end_ns.value <= self.bar_start_ns.value:
            raise ValueError("bar_end_ns must be greater than bar_start_ns")
        if self.available_at_ns.value < self.bar_end_ns.value:
            raise ValueError("completed bar cannot be available before its exclusive bar end")
        if self.high.amount < max(self.open.amount, self.close.amount, self.low.amount):
            raise ValueError("bar high is inconsistent with OHLC values")
        if self.low.amount > min(self.open.amount, self.close.amount, self.high.amount):
            raise ValueError("bar low is inconsistent with OHLC values")
        if self.quote_volume is not None and (
            not self.quote_volume.is_finite() or self.quote_volume < 0
        ):
            raise ValueError("quote volume must be finite and nonnegative")
        if self.trade_count is not None and (
            isinstance(self.trade_count, bool) or self.trade_count < 0
        ):
            raise ValueError("trade count must be nonnegative")
        if self.source_row is not None and self.source_row < 0:
            raise ValueError("source row must be nonnegative")
        if not self.revision_id.strip():
            raise ValueError("revision_id must be nonempty")
