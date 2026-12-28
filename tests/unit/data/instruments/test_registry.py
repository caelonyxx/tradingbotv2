import json
from dataclasses import replace

import pytest

from momentum_research_lab.data.adapters.binance.exchange_info import InstrumentMetadataSnapshot
from momentum_research_lab.data.instruments.constraints import map_binance_filters
from momentum_research_lab.data.instruments.history import (
    MetadataLookupStatus,
    lookup_metadata_as_of,
)
from momentum_research_lab.data.instruments.mappings import create_identity
from momentum_research_lab.data.instruments.registry import InstrumentRegistry
from momentum_research_lab.data.instruments.snapshots import (
    from_exchange_info,
    snapshot_from_bytes,
)
from momentum_research_lab.data.storage.paths import StorageLayout
from momentum_research_lab.domain.enums import InstrumentStatus
from momentum_research_lab.domain.identifiers import InstrumentId, SourceId, VenueId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.hashing import sha256_bytes

SOURCE = SourceId("binance-spot")
VENUE = VenueId("BINANCE")
INSTRUMENT = InstrumentId("binance:btc-usdt")


def identity(instrument_id: InstrumentId = INSTRUMENT, symbol: str = "BTCUSDT"):
    return create_identity(
        instrument_id=instrument_id,
        venue_id=VENUE,
        canonical_symbol="BTC/USDT",
        venue_symbol=symbol,
        base_asset="BTC",
        quote_asset="USDT",
    )


def exchange_snapshot(
    retrieved_at: int,
    *,
    include_filters: bool = True,
    status: str = "TRADING",
    symbol: str = "BTCUSDT",
):
    filters = (
        (
            '{"filterType":"PRICE_FILTER","minPrice":"0.01000000",'
            '"maxPrice":"1000000.00000000","tickSize":"0.01000000"}',
            '{"filterType":"LOT_SIZE","minQty":"0.00100000",'
            '"maxQty":"100000.00000000","stepSize":"0.00100000"}',
            '{"filterType":"MARKET_LOT_SIZE","minQty":"0.00100000",'
            '"maxQty":"50000.00000000","stepSize":"0.00100000"}',
            '{"filterType":"MIN_NOTIONAL","minNotional":"5.00000000",'
            '"applyToMarket":true,"avgPriceMins":5}',
            '{"filterType":"FUTURE_UNKNOWN_FILTER","custom":"keep-me"}',
        )
        if include_filters
        else ()
    )
    raw = json.dumps(
        {"symbol": symbol, "status": status, "filters": filters},
        sort_keys=True,
    ).encode()
    return InstrumentMetadataSnapshot(
        symbol=symbol,
        status=status,
        base_asset="BTC",
        quote_asset="USDT",
        permissions=("SPOT",),
        filters_json=filters,
        retrieved_at_ns=TimestampNs(retrieved_at),
        response_sha256=sha256_bytes(raw),
        raw_response=raw,
        source_documentation_commit="binance-docs-commit",
        unknown_fields_json=('{"futureField":"retained"}',),
    )


def test_filter_mapping_preserves_unknown_source_filters() -> None:
    mapped = map_binance_filters(exchange_snapshot(100).filters_json)
    assert mapped.constraints.tick_size is not None
    assert mapped.constraints.tick_size.amount.as_tuple().exponent == -8
    assert mapped.constraints.quantity_step is not None
    assert mapped.constraints.market_quantity_step is not None
    assert mapped.constraints.minimum_notional is not None
    assert mapped.constraints.minimum_notional == 5
    assert len(mapped.unknown_source_filters) == 1
    assert mapped.unknown_source_filters[0] == exchange_snapshot(100).filters_json[-1]


def test_registry_persists_immutable_snapshot_and_resolves_as_of(tmp_path) -> None:
    registry = InstrumentRegistry(StorageLayout(tmp_path))
    first = registry.register_exchange_snapshot(
        identity(),
        exchange_snapshot(100),
        source_id=SOURCE,
        revision_seq=1,
    )
    assert first.metadata.historical_evidence is False
    assert first.metadata.current_eligible is True
    assert first.metadata.source_status == "TRADING"
    assert first.metadata.unknown_source_fields == ('{"futureField":"retained"}',)
    assert first.metadata.raw_response_path is not None
    loaded = registry.list_snapshots(INSTRUMENT)[0]
    assert snapshot_from_bytes(loaded.to_bytes()) == loaded

    result = lookup_metadata_as_of(
        registry,
        INSTRUMENT,
        valid_at_ns=TimestampNs(150),
        decision_ts_ns=TimestampNs(150),
        snapshot_cutoff_ns=TimestampNs(150),
    )
    assert result.status is MetadataLookupStatus.FOUND
    assert result.record == first.metadata


def test_registry_excludes_future_metadata_and_unknown_constraints(tmp_path) -> None:
    registry = InstrumentRegistry(StorageLayout(tmp_path))
    registry.register_exchange_snapshot(
        identity(),
        exchange_snapshot(100, include_filters=False),
        source_id=SOURCE,
        revision_seq=1,
    )
    record = registry.lookup(
        INSTRUMENT,
        valid_at_ns=TimestampNs(150),
        decision_ts_ns=TimestampNs(99),
        snapshot_cutoff_ns=TimestampNs(150),
    )
    assert record is None
    historical = registry.lookup(
        INSTRUMENT,
        valid_at_ns=TimestampNs(150),
        decision_ts_ns=TimestampNs(150),
        snapshot_cutoff_ns=TimestampNs(150),
    )
    assert historical is not None
    assert historical.constraints.tick_size is None
    assert historical.constraints.quantity_step is None


def test_registry_rejects_overlapping_symbol_identity_collision(tmp_path) -> None:
    registry = InstrumentRegistry(StorageLayout(tmp_path))
    registry.register_exchange_snapshot(
        identity(),
        exchange_snapshot(100),
        source_id=SOURCE,
        revision_seq=1,
    )
    with pytest.raises(ValueError, match="symbol collision"):
        registry.register_exchange_snapshot(
            identity(InstrumentId("binance:other-id")),
            exchange_snapshot(200),
            source_id=SOURCE,
            revision_seq=1,
        )


def test_current_exchange_snapshot_is_not_backdated(tmp_path) -> None:
    registry = InstrumentRegistry(StorageLayout(tmp_path))
    document = registry.register_exchange_snapshot(
        identity(),
        exchange_snapshot(500),
        source_id=SOURCE,
        revision_seq=1,
    )
    assert document.metadata.valid_from_ns == TimestampNs(500)
    assert (
        registry.lookup(
            INSTRUMENT,
            valid_at_ns=TimestampNs(499),
            decision_ts_ns=TimestampNs(600),
            snapshot_cutoff_ns=TimestampNs(600),
        )
        is None
    )


def test_metadata_revisions_record_supersession_and_retraction(tmp_path) -> None:
    registry = InstrumentRegistry(StorageLayout(tmp_path))
    first = registry.register_exchange_snapshot(
        identity(),
        exchange_snapshot(100),
        source_id=SOURCE,
        revision_seq=1,
    )
    second = registry.register_exchange_snapshot(
        identity(),
        exchange_snapshot(200),
        source_id=SOURCE,
        revision_seq=2,
        supersedes_revision_id=first.metadata.revision_id,
    )
    assert second.metadata.supersedes_revision_id == first.metadata.revision_id

    retracted_record = replace(
        second.metadata,
        revision_id="meta-retracted-200",
        revision_seq=3,
        supersedes_revision_id=second.metadata.revision_id,
        retracted=True,
    )
    retracted = replace(second, metadata=retracted_record)
    registry.register_snapshot(retracted)
    result = lookup_metadata_as_of(
        registry,
        INSTRUMENT,
        valid_at_ns=TimestampNs(250),
        decision_ts_ns=TimestampNs(250),
        snapshot_cutoff_ns=TimestampNs(250),
    )
    assert result.status is MetadataLookupStatus.RETRACTED
    assert result.record is None


def test_unknown_metadata_availability_is_explicit(tmp_path) -> None:
    registry = InstrumentRegistry(StorageLayout(tmp_path))
    document = from_exchange_info(
        identity(),
        exchange_snapshot(100),
        source_id=SOURCE,
        raw_response_path="raw/fixture.bin",
        revision_seq=1,
    )
    unknown_record = replace(document.metadata, knowledge_ts_ns=None)
    registry.register_snapshot(replace(document, metadata=unknown_record))
    result = lookup_metadata_as_of(
        registry,
        INSTRUMENT,
        valid_at_ns=TimestampNs(150),
        decision_ts_ns=TimestampNs(150),
        snapshot_cutoff_ns=TimestampNs(150),
    )
    assert result.status is MetadataLookupStatus.UNKNOWN_AVAILABILITY
    assert result.record is None


def test_metadata_outside_snapshot_is_not_visible(tmp_path) -> None:
    registry = InstrumentRegistry(StorageLayout(tmp_path))
    registry.register_exchange_snapshot(
        identity(),
        exchange_snapshot(100),
        source_id=SOURCE,
        revision_seq=1,
    )
    result = lookup_metadata_as_of(
        registry,
        INSTRUMENT,
        valid_at_ns=TimestampNs(150),
        decision_ts_ns=TimestampNs(150),
        snapshot_cutoff_ns=TimestampNs(99),
    )
    assert result.status is MetadataLookupStatus.OUTSIDE_SNAPSHOT


def test_explicit_identity_rejects_base_quote_collision() -> None:
    with pytest.raises(ValueError, match="base and quote currencies must differ"):
        create_identity(
            instrument_id=INSTRUMENT,
            venue_id=VENUE,
            canonical_symbol="BTC/BTC",
            venue_symbol="BTCBTC",
            base_asset="BTC",
            quote_asset="BTC",
        )


def test_registry_resolves_explicit_venue_symbol_mapping(tmp_path) -> None:
    registry = InstrumentRegistry(StorageLayout(tmp_path))
    registry.register_exchange_snapshot(
        identity(),
        exchange_snapshot(100),
        source_id=SOURCE,
        revision_seq=1,
    )
    resolved = registry.resolve_identity(
        VENUE,
        "BTCUSDT",
        valid_at_ns=TimestampNs(150),
        decision_ts_ns=TimestampNs(150),
        snapshot_cutoff_ns=TimestampNs(150),
    )
    assert resolved == identity()


def test_exchange_info_currency_mismatch_is_rejected(tmp_path) -> None:
    registry = InstrumentRegistry(StorageLayout(tmp_path))
    mismatched = create_identity(
        instrument_id=INSTRUMENT,
        venue_id=VENUE,
        canonical_symbol="ETH/USDT",
        venue_symbol="BTCUSDT",
        base_asset="ETH",
        quote_asset="USDT",
    )
    with pytest.raises(ValueError, match="base currency mapping"):
        registry.register_exchange_snapshot(
            mismatched,
            exchange_snapshot(100),
            source_id=SOURCE,
            revision_seq=1,
        )


def test_metadata_revision_path_is_immutable(tmp_path) -> None:
    registry = InstrumentRegistry(StorageLayout(tmp_path))
    document = registry.register_exchange_snapshot(
        identity(),
        exchange_snapshot(100),
        source_id=SOURCE,
        revision_seq=1,
    )
    altered = replace(
        document,
        metadata=replace(document.metadata, status=InstrumentStatus.HALTED),
    )
    with pytest.raises(ValueError, match="already exists with different content"):
        registry.register_snapshot(altered)


def test_invalid_metadata_validity_range_is_rejected(tmp_path) -> None:
    registry = InstrumentRegistry(StorageLayout(tmp_path))
    document = registry.register_exchange_snapshot(
        identity(),
        exchange_snapshot(100),
        source_id=SOURCE,
        revision_seq=1,
    )
    with pytest.raises(ValueError, match="valid_to_ns"):
        replace(document.metadata, valid_to_ns=document.metadata.valid_from_ns)


def test_unknown_exchange_status_does_not_claim_current_eligibility(tmp_path) -> None:
    registry = InstrumentRegistry(StorageLayout(tmp_path))
    document = registry.register_exchange_snapshot(
        identity(),
        exchange_snapshot(100, status="FUTURE_STATUS"),
        source_id=SOURCE,
        revision_seq=1,
    )
    assert document.metadata.status is InstrumentStatus.UNKNOWN
    assert document.metadata.current_eligible is None


def test_same_source_payload_at_new_retrieval_time_is_a_new_snapshot_revision(tmp_path) -> None:
    registry = InstrumentRegistry(StorageLayout(tmp_path))
    first = registry.register_exchange_snapshot(
        identity(),
        exchange_snapshot(100),
        source_id=SOURCE,
        revision_seq=1,
    )
    second = registry.register_exchange_snapshot(
        identity(),
        exchange_snapshot(200),
        source_id=SOURCE,
        revision_seq=2,
    )
    assert second.metadata.supersedes_revision_id == first.metadata.revision_id
    assert first.metadata.response_sha256 == second.metadata.response_sha256
    assert first.metadata.raw_response_path == second.metadata.raw_response_path
    assert first.metadata.revision_id != second.metadata.revision_id


def test_exact_metadata_reingestion_is_idempotent(tmp_path) -> None:
    registry = InstrumentRegistry(StorageLayout(tmp_path))
    snapshot = exchange_snapshot(100)
    first = registry.register_exchange_snapshot(
        identity(), snapshot, source_id=SOURCE, revision_seq=1
    )
    second = registry.register_exchange_snapshot(
        identity(), snapshot, source_id=SOURCE, revision_seq=1
    )
    assert second == first
    assert len(registry.list_revisions(INSTRUMENT)) == 1


def test_symbol_change_closes_prior_mapping_without_backdating(tmp_path) -> None:
    registry = InstrumentRegistry(StorageLayout(tmp_path))
    original = registry.register_exchange_snapshot(
        identity(),
        exchange_snapshot(100),
        source_id=SOURCE,
        revision_seq=1,
    )
    renamed = registry.register_exchange_snapshot(
        identity(symbol="XBTUSDT"),
        exchange_snapshot(200, symbol="XBTUSDT"),
        source_id=SOURCE,
        revision_seq=2,
    )
    assert renamed.metadata.supersedes_revision_id is not None
    old_identity = registry.resolve_identity(
        VENUE,
        "BTCUSDT",
        valid_at_ns=TimestampNs(150),
        decision_ts_ns=TimestampNs(150),
        snapshot_cutoff_ns=TimestampNs(150),
    )
    new_identity = registry.resolve_identity(
        VENUE,
        "XBTUSDT",
        valid_at_ns=TimestampNs(200),
        decision_ts_ns=TimestampNs(200),
        snapshot_cutoff_ns=TimestampNs(200),
    )
    assert old_identity == original.identity
    assert new_identity == renamed.identity


def test_symbol_reuse_requires_evidence_backed_prior_mapping_closure(tmp_path) -> None:
    registry = InstrumentRegistry(StorageLayout(tmp_path))
    first = registry.register_exchange_snapshot(
        identity(),
        exchange_snapshot(100),
        source_id=SOURCE,
        revision_seq=1,
    )
    with pytest.raises(ValueError, match="symbol collision"):
        registry.register_exchange_snapshot(
            identity(InstrumentId("binance:other-id")),
            exchange_snapshot(300),
            source_id=SOURCE,
            revision_seq=1,
        )
    closure = registry.close_identity_mapping(
        INSTRUMENT,
        valid_to_ns=TimestampNs(200),
        observed_at_ns=TimestampNs(250),
        revision_seq=2,
        evidence_reference="official-historical-listing-record",
        delisted=True,
    )
    second_identity = identity(InstrumentId("binance:reused-symbol"))
    second = registry.register_exchange_snapshot(
        second_identity,
        exchange_snapshot(300),
        source_id=SOURCE,
        revision_seq=1,
    )
    assert closure.metadata.valid_to_ns == TimestampNs(200)
    assert closure.metadata.validity_evidence_reference == "official-historical-listing-record"
    assert closure.metadata.delisted_at_ns == TimestampNs(200)
    assert (
        registry.resolve_identity(
            VENUE,
            "BTCUSDT",
            valid_at_ns=TimestampNs(150),
            decision_ts_ns=TimestampNs(250),
            snapshot_cutoff_ns=TimestampNs(250),
        )
        == first.identity
    )
    assert (
        registry.lookup(
            INSTRUMENT,
            valid_at_ns=TimestampNs(250),
            decision_ts_ns=TimestampNs(300),
            snapshot_cutoff_ns=TimestampNs(300),
        )
        is None
    )
    assert (
        registry.resolve_identity(
            VENUE,
            "BTCUSDT",
            valid_at_ns=TimestampNs(300),
            decision_ts_ns=TimestampNs(300),
            snapshot_cutoff_ns=TimestampNs(300),
        )
        == second.identity
    )
