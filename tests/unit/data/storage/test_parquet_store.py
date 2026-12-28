from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from momentum_research_lab.data.storage.parquet_store import ParquetStore
from momentum_research_lab.data.storage.paths import StorageLayout
from momentum_research_lab.data.storage.revisions import compare_bar_revisions
from momentum_research_lab.domain.enums import AvailabilityBasis, MarketDataInterval
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    InstrumentId,
    SourceId,
    VenueId,
)
from momentum_research_lab.domain.market_data import DailyBar
from momentum_research_lab.domain.primitives import Price, Quantity, TimestampNs


def make_bar() -> DailyBar:
    bar_end = TimestampNs(86_400_000_000_000)
    ingested = TimestampNs(bar_end.value + 123_456_789)
    return DailyBar(
        instrument_id=InstrumentId("BINANCE:BTCUSDT"),
        venue_id=VenueId("BINANCE"),
        interval=MarketDataInterval.ONE_DAY,
        bar_start_ns=TimestampNs(0),
        bar_end_ns=bar_end,
        available_at_ns=ingested,
        open=Price(Decimal("100.000000000000000001")),
        high=Price(Decimal("120.000000000000000001")),
        low=Price(Decimal("90.000000000000000001")),
        close=Price(Decimal("110.000000000000000001")),
        base_volume=Quantity(Decimal("1.123456789012345678")),
        source_id=SourceId("binance-spot"),
        revision_id="revision-1",
        quote_volume=Decimal("110.123456789012345678"),
        physical_ingested_at_ns=ingested,
        availability_basis=AvailabilityBasis.UNKNOWN,
        source_file_hash="a" * 64,
        source_file="raw/btc.csv",
    )


def test_parquet_store_round_trip_preserves_decimal_and_nanoseconds(tmp_path: Path) -> None:
    store = ParquetStore(StorageLayout(tmp_path).ensure())
    bar = make_bar()
    references = store.write_bars(
        (bar,),
        dataset_id=DatasetId("dataset-btc"),
        revision_id=DatasetRevisionId("revision-1"),
    )
    assert len(references) == 1
    assert store.read_files(references) == (bar,)


def test_parquet_store_rejects_tampered_file(tmp_path: Path) -> None:
    layout = StorageLayout(tmp_path).ensure()
    store = ParquetStore(layout)
    references = store.write_bars(
        (make_bar(),),
        dataset_id=DatasetId("dataset-btc"),
        revision_id=DatasetRevisionId("revision-1"),
    )
    layout.resolve(references[0].relative_path).write_bytes(b"tampered")
    try:
        store.read_files(references)
    except Exception as exc:
        assert "SHA-256 mismatch" in str(exc)
    else:
        raise AssertionError("tampered Parquet file must be rejected")



def test_revision_comparison_reports_changed_added_and_removed_bars() -> None:
    previous = make_bar()
    changed = replace(
        previous,
        close=Price(Decimal("111.000000000000000001")),
        revision_id="revision-2",
    )
    added = replace(
        previous,
        bar_start_ns=TimestampNs(86_400_000_000_000),
        bar_end_ns=TimestampNs(172_800_000_000_000),
        available_at_ns=TimestampNs(172_800_000_000_123_456_789),
        physical_ingested_at_ns=TimestampNs(172_800_000_000_123_456_789),
        revision_id="revision-2",
    )
    comparison = compare_bar_revisions((previous,), (changed, added))
    assert len(comparison.changed_keys) == 1
    assert len(comparison.added_keys) == 1
    assert len(comparison.removed_keys) == 0
