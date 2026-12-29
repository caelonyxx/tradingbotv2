"""Point-in-time configured instrument universe contracts.

Universe membership is supplied by the Stage 3 PIT metadata query. This module
never falls back to current exchange listings or storage discovery.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from momentum_research_lab.data.instruments.history import (
    MetadataLookupResult,
    MetadataLookupStatus,
)
from momentum_research_lab.domain.enums import InstrumentStatus
from momentum_research_lab.domain.identifiers import InstrumentId, VenueId
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.domain.primitives import Currency, TimestampNs

if TYPE_CHECKING:
    from momentum_research_lab.data.instruments.registry import InstrumentRegistry


class UniverseStatus(StrEnum):
    NOT_YET_LISTED = "NOT_YET_LISTED"
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    DELISTED = "DELISTED"
    UNKNOWN_STATUS = "UNKNOWN_STATUS"
    INCOMPATIBLE_QUOTE_CURRENCY = "INCOMPATIBLE_QUOTE_CURRENCY"


@dataclass(frozen=True, slots=True)
class UniverseInstrument:
    instrument_id: InstrumentId
    venue_id: VenueId
    quote_currency: Currency
    instrument_type: str
    status: UniverseStatus
    metadata_revision: str | None
    listing_at_ns: TimestampNs | None = None
    delisted_at_ns: TimestampNs | None = None
    evidence_reference: str | None = None

    def __post_init__(self) -> None:
        if self.instrument_type != "SPOT":
            raise ValueError("initial Stage 5.4 universe supports SPOT instruments only")
        if self.venue_id != VenueId("binance_spot"):
            raise ValueError("initial Stage 5.4 universe supports Binance Spot only")
        if self.metadata_revision is not None and not self.metadata_revision.strip():
            raise ValueError("metadata_revision must be nonempty when supplied")
        if self.status is UniverseStatus.ACTIVE and self.metadata_revision is None:
            raise ValueError("ACTIVE universe member requires PIT metadata revision")
        if (
            self.listing_at_ns is not None
            and self.delisted_at_ns is not None
            and self.delisted_at_ns.value <= self.listing_at_ns.value
        ):
            raise ValueError("delisting must occur after listing")


@dataclass(frozen=True, slots=True)
class UniverseSnapshot:
    revision: str
    decision_ts_ns: TimestampNs
    quote_currency: Currency
    configured_instruments: tuple[UniverseInstrument, ...]

    def __post_init__(self) -> None:
        if not self.revision.strip():
            raise ValueError("universe revision must be nonempty")
        if self.quote_currency != Currency("USDT"):
            raise ValueError("initial Stage 5.4 universe must be USDT-quoted")
        ids = tuple(item.instrument_id for item in self.configured_instruments)
        if len(ids) != len(set(ids)):
            raise ValueError("universe contains duplicate instrument identifiers")
        if ids != tuple(sorted(ids, key=str)):
            raise ValueError("universe instruments must be sorted by canonical InstrumentId")
        for item in self.configured_instruments:
            if (
                item.quote_currency != self.quote_currency
                and item.status is not UniverseStatus.INCOMPATIBLE_QUOTE_CURRENCY
            ):
                raise ValueError("non-USDT member must be explicitly marked incompatible")
            if (
                item.listing_at_ns is not None
                and item.listing_at_ns.value > self.decision_ts_ns.value
                and item.status is not UniverseStatus.NOT_YET_LISTED
            ):
                raise ValueError("future-listed member must be marked NOT_YET_LISTED")
            if (
                item.delisted_at_ns is not None
                and item.delisted_at_ns.value <= self.decision_ts_ns.value
                and item.status is not UniverseStatus.DELISTED
            ):
                raise ValueError("delisted member must be marked DELISTED")

    @property
    def active(self) -> tuple[UniverseInstrument, ...]:
        return tuple(
            item
            for item in self.configured_instruments
            if item.status is UniverseStatus.ACTIVE
        )


def make_universe_snapshot(
    *,
    revision: str,
    decision_ts_ns: TimestampNs,
    quote_currency: Currency,
    instruments: tuple[UniverseInstrument, ...],
) -> UniverseSnapshot:
    """Canonicalize explicitly configured PIT members without inventing membership."""
    normalized: list[UniverseInstrument] = []
    for item in instruments:
        status = item.status
        if item.quote_currency != quote_currency:
            status = UniverseStatus.INCOMPATIBLE_QUOTE_CURRENCY
        elif item.listing_at_ns is not None and item.listing_at_ns.value > decision_ts_ns.value:
            status = UniverseStatus.NOT_YET_LISTED
        elif item.delisted_at_ns is not None and item.delisted_at_ns.value <= decision_ts_ns.value:
            status = UniverseStatus.DELISTED
        normalized.append(
            UniverseInstrument(
                instrument_id=item.instrument_id,
                venue_id=item.venue_id,
                quote_currency=item.quote_currency,
                instrument_type=item.instrument_type,
                status=status,
                metadata_revision=item.metadata_revision,
                listing_at_ns=item.listing_at_ns,
                delisted_at_ns=item.delisted_at_ns,
                evidence_reference=item.evidence_reference,
            )
        )
    return UniverseSnapshot(
        revision=revision,
        decision_ts_ns=decision_ts_ns,
        quote_currency=quote_currency,
        configured_instruments=tuple(sorted(normalized, key=lambda item: str(item.instrument_id))),
    )


def universe_instrument_from_pit(
    identity: InstrumentIdentity,
    lookup: MetadataLookupResult,
    *,
    decision_ts_ns: TimestampNs,
    expected_quote_currency: Currency,
) -> UniverseInstrument:
    """Translate a Stage 3 PIT metadata result into an explicit universe state.

    No current exchange status is consulted. Missing/unknown PIT evidence stays
    UNKNOWN_STATUS rather than being assumed active or not-yet-listed.
    """
    if identity.venue_id != VenueId("binance_spot"):
        raise ValueError("initial Stage 5.4 universe supports Binance Spot only")
    if identity.quote_currency != expected_quote_currency:
        status = UniverseStatus.INCOMPATIBLE_QUOTE_CURRENCY
        metadata = lookup.record
    elif lookup.status is not MetadataLookupStatus.FOUND or lookup.record is None:
        status = UniverseStatus.UNKNOWN_STATUS
        metadata = None
    else:
        metadata = lookup.record
        if (
            metadata.listing_at_ns is not None
            and metadata.listing_at_ns.value > decision_ts_ns.value
        ):
            status = UniverseStatus.NOT_YET_LISTED
        elif (
            metadata.delisted_at_ns is not None
            and metadata.delisted_at_ns.value <= decision_ts_ns.value
        ):
            status = UniverseStatus.DELISTED
        elif metadata.status is InstrumentStatus.ACTIVE:
            status = UniverseStatus.ACTIVE
        elif metadata.status is InstrumentStatus.DELISTED:
            status = UniverseStatus.DELISTED
        elif metadata.status in (InstrumentStatus.INACTIVE, InstrumentStatus.HALTED):
            status = UniverseStatus.SUSPENDED
        else:
            status = UniverseStatus.UNKNOWN_STATUS
    return UniverseInstrument(
        instrument_id=identity.instrument_id,
        venue_id=identity.venue_id,
        quote_currency=identity.quote_currency,
        instrument_type="SPOT",
        status=status,
        metadata_revision=None if metadata is None else metadata.revision_id,
        listing_at_ns=None if metadata is None else metadata.listing_at_ns,
        delisted_at_ns=None if metadata is None else metadata.delisted_at_ns,
        evidence_reference=(
            None if metadata is None else metadata.validity_evidence_reference
        ),
    )



def resolve_configured_universe(
    registry: InstrumentRegistry,
    identities: tuple[InstrumentIdentity, ...],
    *,
    revision: str,
    decision_ts_ns: TimestampNs,
    snapshot_cutoff_ns: TimestampNs,
    quote_currency: Currency = Currency("USDT"),
) -> UniverseSnapshot:
    """Resolve explicit configured identities through the Stage 3 strict PIT API."""
    from momentum_research_lab.data.instruments.history import lookup_metadata_as_of

    ids = tuple(item.instrument_id for item in identities)
    if len(ids) != len(set(ids)):
        raise ValueError("configured universe contains duplicate instrument identities")
    members = tuple(
        universe_instrument_from_pit(
            identity,
            lookup_metadata_as_of(
                registry,
                identity.instrument_id,
                valid_at_ns=decision_ts_ns,
                decision_ts_ns=decision_ts_ns,
                snapshot_cutoff_ns=snapshot_cutoff_ns,
            ),
            decision_ts_ns=decision_ts_ns,
            expected_quote_currency=quote_currency,
        )
        for identity in sorted(identities, key=lambda item: str(item.instrument_id))
    )
    return make_universe_snapshot(
        revision=revision,
        decision_ts_ns=decision_ts_ns,
        quote_currency=quote_currency,
        instruments=members,
    )
