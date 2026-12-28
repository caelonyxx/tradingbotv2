"""Stage 3 immutable dataset and PIT fixtures feed Stage 4.4 operators."""

from __future__ import annotations

import math
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from momentum_research_lab.computation import (
    ExponentialMovingAverage,
    RollingMean,
    RollingVariance,
)
from momentum_research_lab.data.storage.atomic_writer import AtomicFileWriter
from momentum_research_lab.data.storage.catalog import DatasetCatalog
from momentum_research_lab.data.storage.manifests import DatasetManifest
from momentum_research_lab.data.storage.parquet_store import ParquetStore
from momentum_research_lab.data.storage.paths import StorageLayout
from momentum_research_lab.data.storage.pit import PITCandidate, PointInTimeSelector
from momentum_research_lab.data.storage.query import DatasetQuery, MarketDataQueryService
from momentum_research_lab.domain.enums import (
    AvailabilityBasis,
    DatasetStatus,
    MarketDataInterval,
)
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    InstrumentId,
    SourceId,
    VenueId,
)
from momentum_research_lab.domain.market_data import DailyBar
from momentum_research_lab.domain.primitives import Price, Quantity, TimestampNs

DAY_NS = 86_400_000_000_000
DATASET_ID = DatasetId("stage3-btc-fixture")
REVISION_ID = DatasetRevisionId("stage3-btc-revision-1")
INSTRUMENT_ID = InstrumentId("BINANCE:BTCUSDT")
SOURCE_ID = SourceId("binance-spot")
VENUE_ID = VenueId("BINANCE")


def _bar(index: int, close: str) -> DailyBar:
    start = TimestampNs(index * DAY_NS)
    end = TimestampNs((index + 1) * DAY_NS)
    available = TimestampNs(end.value + 100)
    close_value = Decimal(close)
    return DailyBar(
        instrument_id=INSTRUMENT_ID,
        venue_id=VENUE_ID,
        interval=MarketDataInterval.ONE_DAY,
        bar_start_ns=start,
        bar_end_ns=end,
        available_at_ns=available,
        open=Price(close_value),
        high=Price(close_value + Decimal("1")),
        low=Price(close_value - Decimal("1")),
        close=Price(close_value),
        base_volume=Quantity(Decimal("1")),
        source_id=SOURCE_ID,
        revision_id=str(REVISION_ID),
        physical_ingested_at_ns=available,
        availability_basis=AvailabilityBasis.UNKNOWN,
        source_file_hash="a" * 64,
        source_file="fixture/btc.csv",
    )


def _manifest(bars: tuple[DailyBar, ...], parquet_files) -> DatasetManifest:
    return DatasetManifest(
        dataset_id=DATASET_ID,
        dataset_revision_id=REVISION_ID,
        manifest_schema_version=1,
        storage_schema_version=1,
        venue_id=VENUE_ID,
        instrument_ids=(INSTRUMENT_ID,),
        interval=MarketDataInterval.ONE_DAY,
        start_timestamp_ns=bars[0].bar_start_ns,
        end_timestamp_ns=bars[-1].bar_end_ns,
        source_ids=(SOURCE_ID,),
        source_files=("fixture/btc.csv",),
        source_file_hashes=("a" * 64,),
        checksum_statuses=(("fixture/btc.csv", "VERIFIED"),),
        parser_version="fixture-parser-1",
        validator_version="fixture-validator-1",
        adapter_version="fixture-adapter-1",
        record_count=len(bars),
        valid_record_count=len(bars),
        quarantined_record_count=0,
        duplicate_count=0,
        gap_count=0,
        ingestion_started_at_ns=TimestampNs(10),
        ingestion_completed_at_ns=TimestampNs(20),
        physical_ingested_at_ns=TimestampNs(20),
        as_of_availability_policy="UNKNOWN",
        availability_model_id=None,
        revision_available_at_ns=TimestampNs(20),
        quality_report_reference="reports/fixture-quality.json",
        quality_report_sha256="b" * 64,
        source_documentation_reference="stage3-test-fixture",
        normalized_content_hash="c" * 64,
        dataset_status=DatasetStatus.FROZEN,
        raw_objects=(),
        parquet_files=parquet_files,
    )


def test_pinned_stage3_parquet_and_pit_records_feed_numerical_operators(
    tmp_path: Path,
) -> None:
    bars = tuple(
        _bar(index, value)
        for index, value in enumerate(("100", "102", "99", "105", "108"))
    )
    layout = StorageLayout(tmp_path / "market-data").ensure()
    parquet = ParquetStore(layout)
    references = parquet.write_bars(
        bars,
        dataset_id=DATASET_ID,
        revision_id=REVISION_ID,
    )
    manifest = _manifest(bars, references)
    manifest_path = "manifests/stage3-btc-revision-1.json"
    AtomicFileWriter(layout).write_bytes(manifest_path, manifest.to_bytes())
    catalog = DatasetCatalog(layout)
    catalog.register(manifest, manifest_path)

    query = DatasetQuery(
        dataset_id=DATASET_ID,
        revision_id=REVISION_ID,
        instrument_ids=(INSTRUMENT_ID,),
    )
    pinned = MarketDataQueryService(catalog, parquet).snapshot(query)
    assert pinned == bars

    decision = bars[-1].available_at_ns
    cutoff = bars[-1].as_of_ingest_ns
    candidates = [
        PITCandidate(
            record=bar,
            instrument_id=bar.instrument_id,
            source_id=bar.source_id,
            valid_from_ns=bar.bar_start_ns,
            valid_to_ns=None,
            knowledge_ts_ns=bar.available_at_ns,
            as_of_ingest_ns=bar.as_of_ingest_ns,
            revision_seq=1,
        )
        for bar in pinned
    ]
    future_revision = replace(
        bars[0],
        open=Price(Decimal("999")),
        high=Price(Decimal("1000")),
        low=Price(Decimal("998")),
        close=Price(Decimal("999")),
        revision_id="future-knowledge-revision",
    )
    after_snapshot_revision = replace(
        bars[1],
        open=Price(Decimal("888")),
        high=Price(Decimal("889")),
        low=Price(Decimal("887")),
        close=Price(Decimal("888")),
        revision_id="after-snapshot-revision",
    )
    candidates.extend(
        (
            PITCandidate(
                record=future_revision,
                instrument_id=INSTRUMENT_ID,
                source_id=SOURCE_ID,
                valid_from_ns=bars[0].bar_start_ns,
                valid_to_ns=None,
                knowledge_ts_ns=TimestampNs(decision.value + 1),
                as_of_ingest_ns=cutoff,
                revision_seq=99,
            ),
            PITCandidate(
                record=after_snapshot_revision,
                instrument_id=INSTRUMENT_ID,
                source_id=SOURCE_ID,
                valid_from_ns=bars[1].bar_start_ns,
                valid_to_ns=None,
                knowledge_ts_ns=TimestampNs(decision.value - 1),
                as_of_ingest_ns=TimestampNs(cutoff.value + 1),
                revision_seq=100,
            ),
        )
    )
    pit = PointInTimeSelector.select(
        candidates,
        decision_ts_ns=decision,
        snapshot_cutoff_ns=cutoff,
        instrument_ids=(INSTRUMENT_ID,),
    )
    assert pit.excluded_future_knowledge == 1
    assert pit.excluded_after_snapshot == 1
    assert pit.records == bars

    mean = RollingMean(3)
    variance = RollingVariance(3, ddof=0)
    ema = ExponentialMovingAverage(0.5)
    closes = [float(bar.close.amount) for bar in pit.records]
    for bar, close in zip(pit.records, closes, strict=True):
        timestamp = bar.available_at_ns.value
        mean.update(close, timestamp)
        variance.update(close, timestamp)
        ema.update(close, timestamp)

    window = closes[-3:]
    reference_mean = math.fsum(window) / 3
    reference_variance = math.fsum((value - reference_mean) ** 2 for value in window) / 3
    reference_ema = closes[0]
    for close in closes[1:]:
        reference_ema = 0.5 * close + 0.5 * reference_ema
    assert mean.current().value == reference_mean
    assert variance.current().value == reference_variance
    assert ema.current().value == reference_ema
