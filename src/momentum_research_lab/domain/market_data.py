"""Canonical completed-bar market data records."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from momentum_research_lab.domain.enums import AvailabilityBasis, MarketDataInterval
from momentum_research_lab.domain.identifiers import InstrumentId, SourceId, VenueId
from momentum_research_lab.domain.primitives import Price, Quantity, TimestampNs

_SHA256 = re.compile(r"^[0-9a-f]{64}$")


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
    physical_ingested_at_ns: TimestampNs | None = None
    source_published_at_ns: TimestampNs | None = None
    availability_basis: AvailabilityBasis = AvailabilityBasis.UNKNOWN
    availability_model_id: str | None = None
    availability_model_parameters: tuple[tuple[str, str], ...] = ()
    source_file_hash: str | None = None
    source_file: str | None = None
    taker_buy_base_volume: Decimal | None = None
    taker_buy_quote_volume: Decimal | None = None
    parser_version: str | None = None
    validator_version: str | None = None

    def __post_init__(self) -> None:
        if self.bar_end_ns.value <= self.bar_start_ns.value:
            raise ValueError("bar_end_ns must be greater than bar_start_ns")
        if self.available_at_ns.value < self.bar_end_ns.value:
            raise ValueError("bar cannot be logically available before its exclusive bar end")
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
        if self.physical_ingested_at_ns is not None:
            if self.physical_ingested_at_ns.value < self.bar_end_ns.value:
                raise ValueError("physical ingestion cannot precede the completed bar end")
        if self.source_published_at_ns is not None:
            if self.source_published_at_ns.value < self.bar_end_ns.value:
                raise ValueError("source publication cannot precede the completed bar end")
        if self.source_file_hash is not None and not _SHA256.fullmatch(self.source_file_hash):
            raise ValueError("source_file_hash must be lowercase SHA-256")
        if self.source_file is not None and not self.source_file.strip():
            raise ValueError("source_file must be nonempty when supplied")
        if self.availability_basis is AvailabilityBasis.SOURCE:
            if self.source_published_at_ns is None:
                raise ValueError("SOURCE availability requires source_published_at_ns")
            if self.available_at_ns != self.source_published_at_ns:
                raise ValueError("SOURCE availability must equal source_published_at_ns")
            if self.availability_model_id is not None or self.availability_model_parameters:
                raise ValueError("SOURCE availability cannot include model metadata")
        elif self.availability_basis is AvailabilityBasis.MODELED:
            if not self.availability_model_id or not self.availability_model_id.strip():
                raise ValueError("MODELED availability requires availability_model_id")
            if self.source_published_at_ns is not None:
                raise ValueError("MODELED availability cannot claim a source publication timestamp")
            if not self.availability_model_parameters:
                raise ValueError("MODELED availability requires explicit model parameters")
        elif self.availability_basis is AvailabilityBasis.UNKNOWN:
            if self.source_published_at_ns is not None:
                raise ValueError("UNKNOWN availability cannot claim a source publication timestamp")
            if self.availability_model_id is not None or self.availability_model_parameters:
                raise ValueError("UNKNOWN availability cannot include model metadata")
            if (
                self.physical_ingested_at_ns is not None
                and self.available_at_ns != self.physical_ingested_at_ns
            ):
                raise ValueError(
                    "UNKNOWN availability must use physical ingestion as its conservative cutoff"
                )
        else:
            raise ValueError("unsupported availability basis")
        if len({key for key, _ in self.availability_model_parameters}) != len(
            self.availability_model_parameters
        ):
            raise ValueError("availability model parameter keys must be unique")
        for value, total, label in (
            (self.taker_buy_base_volume, self.base_volume.amount, "base"),
            (self.taker_buy_quote_volume, self.quote_volume, "quote"),
        ):
            if value is not None and (
                not value.is_finite()
                or value < 0
                or (total is not None and value > total)
            ):
                raise ValueError(f"taker-buy {label} volume is outside total volume bounds")
        for name, value in (
            ("parser_version", self.parser_version),
            ("validator_version", self.validator_version),
        ):
            if value is not None and not value.strip():
                raise ValueError(f"{name} must be nonempty when supplied")

    @property
    def as_of_ingest_ns(self) -> TimestampNs:
        """Stage 1 logical availability timestamp; legacy name is available_at_ns."""
        return self.available_at_ns
