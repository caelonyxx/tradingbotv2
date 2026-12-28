"""Manifest-backed local dataset discovery index."""

from __future__ import annotations

import json
from dataclasses import dataclass

from momentum_research_lab.data.storage.atomic_writer import AtomicFileWriter, SingleWriterLock
from momentum_research_lab.data.storage.manifests import DatasetManifest
from momentum_research_lab.data.storage.paths import StorageLayout
from momentum_research_lab.domain.enums import DatasetStatus, MarketDataInterval
from momentum_research_lab.domain.identifiers import DatasetId, DatasetRevisionId, InstrumentId
from momentum_research_lab.infrastructure.hashing import sha256_bytes
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


@dataclass(frozen=True, slots=True)
class DatasetCatalogEntry:
    dataset_id: DatasetId
    revision_id: DatasetRevisionId
    manifest_path: str
    manifest_sha256: str
    instrument_ids: tuple[InstrumentId, ...]
    interval: MarketDataInterval
    start_ns: int
    end_ns: int
    status: DatasetStatus
    record_count: int


class DatasetCatalog:
    """A rebuildable index; immutable manifests remain the source of truth."""

    schema_version = 1
    index_path = "catalog/datasets.json"
    lock_path = "catalog/.datasets.lock"

    def __init__(self, layout: StorageLayout, *, writer: AtomicFileWriter | None = None) -> None:
        self.layout = layout
        self.writer = writer or AtomicFileWriter(layout)
        self.layout.ensure()

    def register(self, manifest: DatasetManifest, manifest_path: str) -> DatasetCatalogEntry:
        path = self.layout.resolve(manifest_path)
        if not path.is_file() or path.is_symlink():
            raise ValueError("catalog registration requires a finalized manifest file")
        payload = path.read_bytes()
        parsed = DatasetManifest.from_bytes(payload)
        if parsed != manifest:
            raise ValueError("manifest file does not match the supplied manifest")
        entry = self._entry(manifest, manifest_path, sha256_bytes(payload))
        with SingleWriterLock(self.layout.resolve(self.lock_path)):
            entries = list(self._load_entries())
            for existing in entries:
                if (
                    existing.dataset_id == entry.dataset_id
                    and existing.revision_id == entry.revision_id
                ):
                    if existing != entry:
                        raise ValueError(
                            "dataset revision is already registered with different metadata"
                        )
                    return existing
            entries.append(entry)
            entries.sort(key=lambda item: (str(item.dataset_id), str(item.revision_id)))
            self.writer.write_bytes(
                self.index_path,
                canonical_json_bytes(
                    {
                        "schema_version": self.schema_version,
                        "entries": [self._to_dict(item) for item in entries],
                    }
                ),
                allow_replace=True,
            )
        return entry

    def discover(
        self,
        *,
        instrument_ids: tuple[InstrumentId, ...] = (),
        interval: MarketDataInterval | None = None,
        start_ns: int | None = None,
        end_ns: int | None = None,
        statuses: tuple[DatasetStatus, ...] = (),
    ) -> tuple[DatasetCatalogEntry, ...]:
        instruments = {str(item) for item in instrument_ids}
        results = []
        for entry in self._load_entries():
            if instruments and not instruments.intersection(
                str(item) for item in entry.instrument_ids
            ):
                continue
            if interval is not None and entry.interval is not interval:
                continue
            if start_ns is not None and entry.end_ns < start_ns:
                continue
            if end_ns is not None and entry.start_ns > end_ns:
                continue
            if statuses and entry.status not in statuses:
                continue
            results.append(entry)
        return tuple(results)

    def revisions(self, dataset_id: DatasetId) -> tuple[DatasetCatalogEntry, ...]:
        return tuple(item for item in self._load_entries() if item.dataset_id == dataset_id)

    def get_manifest(self, entry: DatasetCatalogEntry) -> DatasetManifest:
        path = self.layout.resolve(entry.manifest_path)
        payload = path.read_bytes()
        if sha256_bytes(payload) != entry.manifest_sha256:
            raise ValueError("catalog manifest checksum mismatch")
        return DatasetManifest.from_bytes(payload)

    def _load_entries(self) -> tuple[DatasetCatalogEntry, ...]:
        path = self.layout.resolve(self.index_path)
        if not path.exists():
            return ()
        if path.is_symlink():
            raise ValueError("catalog index must not be a symlink")
        data = json.loads(path.read_bytes())
        if data.get("schema_version") != self.schema_version:
            raise ValueError("unsupported dataset catalog schema version")
        return tuple(self._from_dict(item) for item in data["entries"])

    @staticmethod
    def _entry(
        manifest: DatasetManifest, manifest_path: str, manifest_hash: str
    ) -> DatasetCatalogEntry:
        return DatasetCatalogEntry(
            dataset_id=manifest.dataset_id,
            revision_id=manifest.dataset_revision_id,
            manifest_path=manifest_path,
            manifest_sha256=manifest_hash,
            instrument_ids=manifest.instrument_ids,
            interval=manifest.interval,
            start_ns=manifest.start_timestamp_ns.value,
            end_ns=manifest.end_timestamp_ns.value,
            status=manifest.dataset_status,
            record_count=manifest.record_count,
        )

    @staticmethod
    def _to_dict(entry: DatasetCatalogEntry) -> dict[str, object]:
        return {
            "dataset_id": str(entry.dataset_id),
            "revision_id": str(entry.revision_id),
            "manifest_path": entry.manifest_path,
            "manifest_sha256": entry.manifest_sha256,
            "instrument_ids": [str(item) for item in entry.instrument_ids],
            "interval": entry.interval.value,
            "start_ns": entry.start_ns,
            "end_ns": entry.end_ns,
            "status": entry.status.value,
            "record_count": entry.record_count,
        }

    @staticmethod
    def _from_dict(data: dict[str, object]) -> DatasetCatalogEntry:
        raw_instruments = data["instrument_ids"]
        raw_start = data["start_ns"]
        raw_end = data["end_ns"]
        raw_count = data["record_count"]
        if not isinstance(raw_instruments, list) or any(
            not isinstance(item, str) for item in raw_instruments
        ):
            raise ValueError("catalog instrument_ids must be a list of strings")
        if isinstance(raw_start, bool) or not isinstance(raw_start, int):
            raise ValueError("catalog start_ns must be an integer")
        if isinstance(raw_end, bool) or not isinstance(raw_end, int):
            raise ValueError("catalog end_ns must be an integer")
        if isinstance(raw_count, bool) or not isinstance(raw_count, int):
            raise ValueError("catalog record_count must be an integer")
        return DatasetCatalogEntry(
            dataset_id=DatasetId(str(data["dataset_id"])),
            revision_id=DatasetRevisionId(str(data["revision_id"])),
            manifest_path=str(data["manifest_path"]),
            manifest_sha256=str(data["manifest_sha256"]),
            instrument_ids=tuple(InstrumentId(item) for item in raw_instruments),
            interval=MarketDataInterval(str(data["interval"])),
            start_ns=raw_start,
            end_ns=raw_end,
            status=DatasetStatus(str(data["status"])),
            record_count=raw_count,
        )
