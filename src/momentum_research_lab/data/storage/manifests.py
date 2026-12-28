"""Immutable dataset, raw-object and Parquet file manifest records."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from momentum_research_lab.domain.enums import DatasetStatus, MarketDataInterval
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    InstrumentId,
    SourceId,
    VenueId,
)
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes

_SHA256 = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True, slots=True)
class RawObjectReference:
    source_id: SourceId
    content_sha256: str
    relative_path: str
    byte_size: int
    acquired_at_ns: TimestampNs
    retrieval_method: str
    checksum_status: str
    source_url: str | None = None
    metadata: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if not _SHA256.fullmatch(self.content_sha256):
            raise ValueError("raw object content_sha256 must be lowercase SHA-256")
        if not self.relative_path or self.relative_path.startswith("/"):
            raise ValueError("raw object path must be nonempty and relative")
        if self.byte_size < 0:
            raise ValueError("raw object byte_size must be nonnegative")
        if not self.retrieval_method or not self.checksum_status:
            raise ValueError("raw object retrieval method and checksum status are required")


@dataclass(frozen=True, slots=True)
class ParquetFileReference:
    relative_path: str
    sha256: str
    byte_size: int
    record_count: int
    venue_id: VenueId
    instrument_id: InstrumentId
    interval: MarketDataInterval
    year: int

    def __post_init__(self) -> None:
        if not self.relative_path or self.relative_path.startswith("/"):
            raise ValueError("Parquet path must be nonempty and relative")
        if not _SHA256.fullmatch(self.sha256):
            raise ValueError("Parquet file sha256 must be lowercase SHA-256")
        if self.byte_size < 1 or self.record_count < 1:
            raise ValueError("Parquet file size and record count must be positive")
        if not 1970 <= self.year <= 2262:
            raise ValueError("Parquet partition year is outside supported epoch-ns range")


@dataclass(frozen=True, slots=True)
class DatasetManifest:
    dataset_id: DatasetId
    dataset_revision_id: DatasetRevisionId
    manifest_schema_version: int
    storage_schema_version: int
    venue_id: VenueId
    instrument_ids: tuple[InstrumentId, ...]
    interval: MarketDataInterval
    start_timestamp_ns: TimestampNs
    end_timestamp_ns: TimestampNs
    source_ids: tuple[SourceId, ...]
    source_files: tuple[str, ...]
    source_file_hashes: tuple[str, ...]
    checksum_statuses: tuple[tuple[str, str], ...]
    parser_version: str
    validator_version: str
    adapter_version: str
    record_count: int
    valid_record_count: int
    quarantined_record_count: int
    duplicate_count: int
    gap_count: int
    ingestion_started_at_ns: TimestampNs
    ingestion_completed_at_ns: TimestampNs
    physical_ingested_at_ns: TimestampNs
    as_of_availability_policy: str
    availability_model_id: str | None
    revision_available_at_ns: TimestampNs
    quality_report_reference: str
    quality_report_sha256: str
    source_documentation_reference: str
    normalized_content_hash: str
    dataset_status: DatasetStatus
    raw_objects: tuple[RawObjectReference, ...]
    parquet_files: tuple[ParquetFileReference, ...]
    supersedes_revision_id: DatasetRevisionId | None = None

    def __post_init__(self) -> None:
        if self.manifest_schema_version != 1:
            raise ValueError("unsupported dataset manifest schema version")
        if self.storage_schema_version != 1:
            raise ValueError("unsupported normalized storage schema version")
        if self.end_timestamp_ns.value < self.start_timestamp_ns.value:
            raise ValueError("dataset end timestamp must not precede start")
        if self.ingestion_completed_at_ns.value < self.ingestion_started_at_ns.value:
            raise ValueError("ingestion completion cannot precede ingestion start")
        counts = (
            self.record_count,
            self.valid_record_count,
            self.quarantined_record_count,
            self.duplicate_count,
            self.gap_count,
        )
        if any(value < 0 for value in counts):
            raise ValueError("manifest counts must be nonnegative")
        if self.record_count != self.valid_record_count:
            raise ValueError("normalized record_count must equal valid_record_count")
        if sum(item.record_count for item in self.parquet_files) != self.record_count:
            raise ValueError("Parquet file row counts do not match manifest record_count")
        if any(not _SHA256.fullmatch(item) for item in self.source_file_hashes):
            raise ValueError("source_file_hashes must contain lowercase SHA-256 values")
        if not _SHA256.fullmatch(self.quality_report_sha256):
            raise ValueError("quality_report_sha256 must be lowercase SHA-256")
        if not _SHA256.fullmatch(self.normalized_content_hash):
            raise ValueError("normalized_content_hash must be lowercase SHA-256")
        if self.as_of_availability_policy not in {"SOURCE", "MODELED", "UNKNOWN"}:
            raise ValueError("unknown as-of availability policy")
        if self.as_of_availability_policy == "MODELED":
            if not self.availability_model_id or not self.availability_model_id.strip():
                raise ValueError("MODELED manifest requires availability_model_id")
        elif self.availability_model_id is not None:
            raise ValueError("only MODELED manifests may declare availability_model_id")
        required_text = (
            self.parser_version,
            self.validator_version,
            self.adapter_version,
            self.quality_report_reference,
            self.source_documentation_reference,
        )
        if any(not value.strip() for value in required_text):
            raise ValueError("manifest version and provenance references must be nonempty")
        if not self.instrument_ids:
            raise ValueError("dataset manifest requires at least one instrument")
        if not self.source_ids:
            raise ValueError("dataset manifest requires at least one source")

    def to_bytes(self) -> bytes:
        return canonical_json_bytes(self)

    @classmethod
    def from_bytes(cls, content: bytes) -> DatasetManifest:
        try:
            data = json.loads(content)
            return cls(
                dataset_id=DatasetId(data["dataset_id"]),
                dataset_revision_id=DatasetRevisionId(data["dataset_revision_id"]),
                manifest_schema_version=int(data["manifest_schema_version"]),
                storage_schema_version=int(data["storage_schema_version"]),
                venue_id=VenueId(data["venue_id"]),
                instrument_ids=tuple(InstrumentId(item) for item in data["instrument_ids"]),
                interval=MarketDataInterval(data["interval"]),
                start_timestamp_ns=TimestampNs(data["start_timestamp_ns"]),
                end_timestamp_ns=TimestampNs(data["end_timestamp_ns"]),
                source_ids=tuple(SourceId(item) for item in data["source_ids"]),
                source_files=tuple(data["source_files"]),
                source_file_hashes=tuple(data["source_file_hashes"]),
                checksum_statuses=tuple(
                    (str(item[0]), str(item[1])) for item in data["checksum_statuses"]
                ),
                parser_version=data["parser_version"],
                validator_version=data["validator_version"],
                adapter_version=data["adapter_version"],
                record_count=int(data["record_count"]),
                valid_record_count=int(data["valid_record_count"]),
                quarantined_record_count=int(data["quarantined_record_count"]),
                duplicate_count=int(data["duplicate_count"]),
                gap_count=int(data["gap_count"]),
                ingestion_started_at_ns=TimestampNs(data["ingestion_started_at_ns"]),
                ingestion_completed_at_ns=TimestampNs(data["ingestion_completed_at_ns"]),
                physical_ingested_at_ns=TimestampNs(data["physical_ingested_at_ns"]),
                as_of_availability_policy=data["as_of_availability_policy"],
                availability_model_id=data["availability_model_id"],
                revision_available_at_ns=TimestampNs(data["revision_available_at_ns"]),
                quality_report_reference=data["quality_report_reference"],
                quality_report_sha256=data["quality_report_sha256"],
                source_documentation_reference=data["source_documentation_reference"],
                normalized_content_hash=data["normalized_content_hash"],
                dataset_status=DatasetStatus(data["dataset_status"]),
                raw_objects=tuple(
                    RawObjectReference(
                        source_id=SourceId(item["source_id"]),
                        content_sha256=item["content_sha256"],
                        relative_path=item["relative_path"],
                        byte_size=int(item["byte_size"]),
                        acquired_at_ns=TimestampNs(item["acquired_at_ns"]),
                        retrieval_method=item["retrieval_method"],
                        checksum_status=item["checksum_status"],
                        source_url=item["source_url"],
                        metadata=tuple(
                            (str(pair[0]), str(pair[1])) for pair in item["metadata"]
                        ),
                    )
                    for item in data["raw_objects"]
                ),
                parquet_files=tuple(
                    ParquetFileReference(
                        relative_path=item["relative_path"],
                        sha256=item["sha256"],
                        byte_size=int(item["byte_size"]),
                        record_count=int(item["record_count"]),
                        venue_id=VenueId(item["venue_id"]),
                        instrument_id=InstrumentId(item["instrument_id"]),
                        interval=MarketDataInterval(item["interval"]),
                        year=int(item["year"]),
                    )
                    for item in data["parquet_files"]
                ),
                supersedes_revision_id=(
                    DatasetRevisionId(data["supersedes_revision_id"])
                    if data["supersedes_revision_id"] is not None
                    else None
                ),
            )
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ValueError("invalid or unsupported dataset manifest payload") from exc
