"""Canonical instrument identity and time-versioned metadata."""

import re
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
    tick_size: Price | None = None
    quantity_step: Quantity | None = None
    minimum_quantity: Quantity | None = None
    minimum_notional: Decimal | None = None
    minimum_price: Price | None = None
    maximum_price: Price | None = None
    maximum_quantity: Quantity | None = None
    maximum_notional: Decimal | None = None
    market_quantity_step: Quantity | None = None
    market_minimum_quantity: Quantity | None = None
    market_maximum_quantity: Quantity | None = None

    def __post_init__(self) -> None:
        for name in (
            "tick_size",
            "quantity_step",
            "minimum_quantity",
            "minimum_price",
            "maximum_price",
            "maximum_quantity",
            "market_quantity_step",
            "market_minimum_quantity",
            "market_maximum_quantity",
        ):
            value = getattr(self, name)
            if value is not None and value.amount <= 0:
                raise ValueError(f"{name} must be positive when supplied")
        if (
            self.minimum_price is not None
            and self.maximum_price is not None
            and self.maximum_price.amount < self.minimum_price.amount
        ):
            raise ValueError("maximum_price must not be below minimum_price")
        if (
            self.minimum_quantity is not None
            and self.maximum_quantity is not None
            and self.maximum_quantity.amount < self.minimum_quantity.amount
        ):
            raise ValueError("maximum_quantity must not be below minimum_quantity")
        for name in ("minimum_notional", "maximum_notional"):
            value = getattr(self, name)
            if value is not None and (not value.is_finite() or value < 0):
                raise ValueError(f"{name} must be finite and nonnegative")
        if (
            self.minimum_notional is not None
            and self.maximum_notional is not None
            and self.maximum_notional < self.minimum_notional
        ):
            raise ValueError("maximum_notional must not be below minimum_notional")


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
    knowledge_ts_ns: TimestampNs | None = None
    physical_ingested_at_ns: TimestampNs | None = None
    revision_seq: int = 0
    response_sha256: str | None = None
    metadata_schema_version: int = 1
    source_filters: tuple[str, ...] = ()
    unknown_source_filters: tuple[str, ...] = ()
    raw_response_path: str | None = None
    historical_evidence: bool = False
    supersedes_revision_id: str | None = None
    retracted: bool = False
    listing_at_ns: TimestampNs | None = None
    delisted_at_ns: TimestampNs | None = None
    current_eligible: bool | None = None
    source_status: str | None = None
    unknown_source_fields: tuple[str, ...] = ()
    validity_evidence_reference: str | None = None

    def __post_init__(self) -> None:
        if self.valid_to_ns is not None and self.valid_to_ns.value <= self.valid_from_ns.value:
            raise ValueError("valid_to_ns must be greater than valid_from_ns")
        if not self.revision_id.strip():
            raise ValueError("revision_id must be nonempty")
        if self.revision_seq < 0:
            raise ValueError("revision_seq must be nonnegative")
        if self.supersedes_revision_id == self.revision_id:
            raise ValueError("a metadata revision cannot supersede itself")
        if self.supersedes_revision_id is not None and not self.supersedes_revision_id.strip():
            raise ValueError("supersedes_revision_id must be nonempty when supplied")
        if self.metadata_schema_version != 1:
            raise ValueError("unsupported instrument metadata schema version")
        if self.response_sha256 is not None and not re.fullmatch(
            r"[0-9a-f]{64}", self.response_sha256
        ):
            raise ValueError("response_sha256 must be lowercase SHA-256")
        if self.raw_response_path is not None and (
            not self.raw_response_path or self.raw_response_path.startswith("/")
        ):
            raise ValueError("raw response path must be nonempty and relative")
        if self.physical_ingested_at_ns is not None:
            if self.physical_ingested_at_ns.value < self.as_of_ingest_ns.value:
                raise ValueError("physical ingestion cannot precede logical as-of availability")
        if (
            self.listing_at_ns is not None
            and self.delisted_at_ns is not None
            and self.delisted_at_ns.value <= self.listing_at_ns.value
        ):
            raise ValueError("delisted_at_ns must be after listing_at_ns")
        if self.source_status is not None and not self.source_status.strip():
            raise ValueError("source_status must be nonempty when supplied")
        if (
            self.validity_evidence_reference is not None
            and not self.validity_evidence_reference.strip()
        ):
            raise ValueError("validity_evidence_reference must be nonempty when supplied")
