"""Point-in-time configured instrument universe contracts.

Universe membership is supplied by the Stage 3 PIT metadata query. This module
never falls back to current exchange listings or storage discovery.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from momentum_research_lab.domain.identifiers import InstrumentId, VenueId
from momentum_research_lab.domain.primitives import Currency, TimestampNs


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
        if not self.instrument_type.strip():
            raise ValueError("instrument_type must be nonempty")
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
        ids = tuple(item.instrument_id for item in self.configured_instruments)
        if len(ids) != len(set(ids)):
            raise ValueError("universe contains duplicate instrument identifiers")
        if ids != tuple(sorted(ids, key=str)):
            raise ValueError("universe instruments must be sorted by canonical InstrumentId")
        if any(item.quote_currency != self.quote_currency for item in self.configured_instruments):
            raise ValueError("universe quote currency mismatch")

    @property
    def active(self) -> tuple[UniverseInstrument, ...]:
        return tuple(item for item in self.configured_instruments if item.status is UniverseStatus.ACTIVE)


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
