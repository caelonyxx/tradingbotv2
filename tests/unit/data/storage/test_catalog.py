from pathlib import Path

from momentum_research_lab.data.storage.atomic_writer import AtomicFileWriter
from momentum_research_lab.data.storage.catalog import DatasetCatalog
from momentum_research_lab.data.storage.manifests import DatasetManifest, ParquetFileReference
from momentum_research_lab.data.storage.paths import StorageLayout
from momentum_research_lab.domain.enums import DatasetStatus, MarketDataInterval
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    InstrumentId,
    SourceId,
    VenueId,
)
from momentum_research_lab.domain.primitives import TimestampNs

DATASET = DatasetId("dataset-btc")
REVISION = DatasetRevisionId("revision-1")
INSTRUMENT = InstrumentId("BINANCE:BTCUSDT")
VENUE = VenueId("BINANCE")
SOURCE = SourceId("binance-spot")


def make_manifest() -> DatasetManifest:
    return DatasetManifest(
        dataset_id=DATASET,
        dataset_revision_id=REVISION,
        manifest_schema_version=1,
        storage_schema_version=1,
        venue_id=VENUE,
        instrument_ids=(INSTRUMENT,),
        interval=MarketDataInterval.ONE_DAY,
        start_timestamp_ns=TimestampNs(0),
        end_timestamp_ns=TimestampNs(86_400_000_000_000),
        source_ids=(SOURCE,),
        source_files=("btc.csv",),
        source_file_hashes=("a" * 64,),
        checksum_statuses=(("btc.csv", "VERIFIED"),),
        parser_version="1",
        validator_version="1",
        adapter_version="1",
        record_count=1,
        valid_record_count=1,
        quarantined_record_count=0,
        duplicate_count=0,
        gap_count=0,
        ingestion_started_at_ns=TimestampNs(100),
        ingestion_completed_at_ns=TimestampNs(200),
        physical_ingested_at_ns=TimestampNs(200),
        as_of_availability_policy="UNKNOWN",
        availability_model_id=None,
        revision_available_at_ns=TimestampNs(200),
        quality_report_reference="reports/quality.json",
        quality_report_sha256="b" * 64,
        source_documentation_reference="binance-public-data",
        normalized_content_hash="c" * 64,
        dataset_status=DatasetStatus.FROZEN,
        raw_objects=(),
        parquet_files=(
            ParquetFileReference(
                relative_path="normalized/part-00000.parquet",
                sha256="d" * 64,
                byte_size=100,
                record_count=1,
                venue_id=VENUE,
                instrument_id=INSTRUMENT,
                interval=MarketDataInterval.ONE_DAY,
                year=1970,
            ),
        ),
    )


def test_catalog_register_discover_and_retrieve_manifest(tmp_path: Path) -> None:
    layout = StorageLayout(tmp_path).ensure()
    manifest = make_manifest()
    path = "manifests/dataset-btc-revision-1.json"
    AtomicFileWriter(layout).write_bytes(path, manifest.to_bytes())
    catalog = DatasetCatalog(layout)

    entry = catalog.register(manifest, path)

    assert catalog.discover(instrument_ids=(INSTRUMENT,)) == (entry,)
    assert catalog.revisions(DATASET) == (entry,)
    assert catalog.get_manifest(entry) == manifest


def test_catalog_rejects_manifest_tampering(tmp_path: Path) -> None:
    layout = StorageLayout(tmp_path).ensure()
    manifest = make_manifest()
    path = "manifests/dataset-btc-revision-1.json"
    AtomicFileWriter(layout).write_bytes(path, manifest.to_bytes())
    catalog = DatasetCatalog(layout)
    entry = catalog.register(manifest, path)
    target = layout.resolve(path)
    target.write_bytes(b"{}")

    try:
        catalog.get_manifest(entry)
    except ValueError as exc:
        assert "checksum mismatch" in str(exc)
    else:
        raise AssertionError("tampered manifest must be rejected")
