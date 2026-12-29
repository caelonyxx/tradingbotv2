from __future__ import annotations

from typing import Any

import pytest

from momentum_research_lab.data.instruments.history import (
    MetadataLookupResult,
    MetadataLookupStatus,
)
from momentum_research_lab.domain.enums import InstrumentStatus
from momentum_research_lab.domain.identifiers import InstrumentId, SourceId, VenueId
from momentum_research_lab.domain.instruments import (
    InstrumentConstraints,
    InstrumentIdentity,
    InstrumentMetadataRecord,
)
from momentum_research_lab.domain.primitives import Currency, TimestampNs
from momentum_research_lab.strategies.universe import (
    UniverseStatus,
    make_universe_snapshot,
    resolve_configured_universe,
    universe_instrument_from_pit,
)

DECISION = TimestampNs(100)
CUTOFF = TimestampNs(100)


def _identity(symbol: str, quote: str = "USDT") -> InstrumentIdentity:
    return InstrumentIdentity(
        InstrumentId(symbol),
        VenueId("binance_spot"),
        symbol,
        Currency("BTC"),
        Currency(quote),
        symbol,
    )


def _record(
    symbol: str,
    status: InstrumentStatus = InstrumentStatus.ACTIVE,
    *,
    listing_at: int = 0,
    delisted_at: int | None = None,
) -> InstrumentMetadataRecord:
    return InstrumentMetadataRecord(
        instrument_id=InstrumentId(symbol),
        valid_from_ns=TimestampNs(0),
        valid_to_ns=None,
        as_of_ingest_ns=TimestampNs(10),
        revision_id="metadata-" + symbol,
        status=status,
        source_id=SourceId("binance"),
        constraints=InstrumentConstraints(),
        knowledge_ts_ns=TimestampNs(10),
        listing_at_ns=TimestampNs(listing_at),
        delisted_at_ns=None if delisted_at is None else TimestampNs(delisted_at),
    )


def test_pit_status_mapping_covers_suspended_delisted_and_unknown() -> None:
    suspended = universe_instrument_from_pit(
        _identity("HALTEDUSDT"),
        MetadataLookupResult(
            MetadataLookupStatus.FOUND,
            _record("HALTEDUSDT", InstrumentStatus.HALTED),
        ),
        decision_ts_ns=DECISION,
        expected_quote_currency=Currency("USDT"),
    )
    delisted = universe_instrument_from_pit(
        _identity("GONEUSDT"),
        MetadataLookupResult(
            MetadataLookupStatus.FOUND,
            _record("GONEUSDT", InstrumentStatus.DELISTED),
        ),
        decision_ts_ns=DECISION,
        expected_quote_currency=Currency("USDT"),
    )
    unknown = universe_instrument_from_pit(
        _identity("UNKNOWNUSDT"),
        MetadataLookupResult(MetadataLookupStatus.RETRACTED, None),
        decision_ts_ns=DECISION,
        expected_quote_currency=Currency("USDT"),
    )
    assert suspended.status is UniverseStatus.SUSPENDED
    assert delisted.status is UniverseStatus.DELISTED
    assert unknown.status is UniverseStatus.UNKNOWN_STATUS


def test_pit_listing_and_delisting_boundaries_are_point_in_time() -> None:
    future = universe_instrument_from_pit(
        _identity("FUTUREUSDT"),
        MetadataLookupResult(
            MetadataLookupStatus.FOUND,
            _record("FUTUREUSDT", listing_at=200),
        ),
        decision_ts_ns=DECISION,
        expected_quote_currency=Currency("USDT"),
    )
    delisted_by_boundary = universe_instrument_from_pit(
        _identity("OLDUSDT"),
        MetadataLookupResult(
            MetadataLookupStatus.FOUND,
            _record("OLDUSDT", delisted_at=90),
        ),
        decision_ts_ns=DECISION,
        expected_quote_currency=Currency("USDT"),
    )
    assert future.status is UniverseStatus.NOT_YET_LISTED
    assert delisted_by_boundary.status is UniverseStatus.DELISTED


def test_incompatible_quote_and_venue_are_never_active() -> None:
    incompatible = universe_instrument_from_pit(
        _identity("ETHBTC", "BTC"),
        MetadataLookupResult(
            MetadataLookupStatus.FOUND,
            _record("ETHBTC"),
        ),
        decision_ts_ns=DECISION,
        expected_quote_currency=Currency("USDT"),
    )
    assert incompatible.status is UniverseStatus.INCOMPATIBLE_QUOTE_CURRENCY
    wrong_venue = InstrumentIdentity(
        InstrumentId("BTCUSDT"),
        VenueId("other_venue"),
        "BTCUSDT",
        Currency("BTC"),
        Currency("USDT"),
        "BTCUSDT",
    )
    with pytest.raises(ValueError, match="Binance Spot"):
        universe_instrument_from_pit(
            wrong_venue,
            MetadataLookupResult(MetadataLookupStatus.FOUND, _record("BTCUSDT")),
            decision_ts_ns=DECISION,
            expected_quote_currency=Currency("USDT"),
        )


def test_configured_universe_resolves_only_through_stage3_pit_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import momentum_research_lab.data.instruments.history as history

    identities = (_identity("ETHUSDT"), _identity("BTCUSDT"))
    records = {
        item.instrument_id: MetadataLookupResult(
            MetadataLookupStatus.FOUND,
            _record(str(item.instrument_id)),
        )
        for item in identities
    }
    observed: list[tuple[InstrumentId, TimestampNs, TimestampNs]] = []

    def lookup(
        registry: Any,
        instrument_id: InstrumentId,
        *,
        valid_at_ns: TimestampNs,
        decision_ts_ns: TimestampNs,
        snapshot_cutoff_ns: TimestampNs,
    ) -> MetadataLookupResult:
        observed.append((instrument_id, valid_at_ns, snapshot_cutoff_ns))
        return records[instrument_id]

    monkeypatch.setattr(history, "lookup_metadata_as_of", lookup)
    snapshot = resolve_configured_universe(
        object(),
        identities,
        revision="pit-universe-r1",
        decision_ts_ns=DECISION,
        snapshot_cutoff_ns=CUTOFF,
    )
    assert tuple(str(x.instrument_id) for x in snapshot.configured_instruments) == (
        "BTCUSDT",
        "ETHUSDT",
    )
    assert snapshot.active == snapshot.configured_instruments
    assert len(observed) == 2
    assert all(row[1] == DECISION and row[2] == CUTOFF for row in observed)


def test_snapshot_rejects_future_member_claimed_active() -> None:
    from momentum_research_lab.strategies.universe import UniverseInstrument

    member = UniverseInstrument(
        InstrumentId("FUTUREUSDT"),
        VenueId("binance_spot"),
        Currency("USDT"),
        "SPOT",
        UniverseStatus.ACTIVE,
        "metadata-future",
        listing_at_ns=TimestampNs(200),
    )
    with pytest.raises(ValueError, match="NOT_YET_LISTED"):
        from momentum_research_lab.strategies.universe import UniverseSnapshot

        UniverseSnapshot("r1", DECISION, Currency("USDT"), (member,))
