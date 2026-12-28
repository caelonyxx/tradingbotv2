"""Canonical instrument identity and time-versioned metadata."""

from dataclasses import dataclass
from decimal import Decimal

from momentum_research_lab.domain.enums import InstrumentStatus
from momentum_research_lab.domain.identifiers import InstrumentId, SourceId, VenueId
from momentum_research_lab.domain.primitives import Currency, Price, Quantity, TimestampNs


@dataclass(frozen=True, slots=True)
class InstrumentIdentity:
    instrument_id: InstrumentId
    venue_id: VenueId
    canonical_symbol: str
    base_currency: Currency
    quote_currency: Currency
    venue_symbol: str

    def __post_init__(self) -> None:
        if not self.canonical_symbol.strip() or not self.venue_symbol.strip():
            raise ValueError("canonical and venue symbols must be nonempty")
        if self.base_currency == self.quote_currency:
            raise ValueError("base and quote currencies must differ")


@dataclass(frozen=True, slots=True)
class InstrumentConstraints:
    tick_size: Price
    quantity_step: Quantity
    minimum_quantity: Quantity
    minimum_notional: Decimal

    def __post_init__(self) -> None:
        if self.quantity_step.amount <= 0:
            raise ValueError("quantity step must be positive")
        if self.minimum_quantity.amount <= 0:
            raise ValueError("minimum quantity must be positive")
        if not self.minimum_notional.is_finite() or self.minimum_notional < 0:
            raise ValueError("minimum notional must be finite and nonnegative")


@dataclass(frozen=True, slots=True)
class InstrumentMetadataRecord:
    instrument_id: InstrumentId
    valid_from_ns: TimestampNs
    valid_to_ns: TimestampNs | None
    as_of_ingest_ns: TimestampNs
    revision_id: str
    status: InstrumentStatus
    source_id: SourceId
    constraints: InstrumentConstraints

    def __post_init__(self) -> None:
        if self.valid_to_ns is not None and self.valid_to_ns.value <= self.valid_from_ns.value:
            raise ValueError("valid_to_ns must be greater than valid_from_ns")
        if not self.revision_id.strip():
            raise ValueError("revision_id must be nonempty")
