"""Typed query facade over immutable dataset revisions."""

from __future__ import annotations

from dataclasses import dataclass

from momentum_research_lab.data.storage.catalog import DatasetCatalog
from momentum_research_lab.data.storage.manifests import DatasetManifest
from momentum_research_lab.data.storage.parquet_store import ParquetStore
from momentum_research_lab.data.storage.pit import PITCandidate, PITQueryResult, PointInTimeSelector
from momentum_research_lab.domain.identifiers import DatasetId, DatasetRevisionId, InstrumentId
from momentum_research_lab.domain.market_data import DailyBar
from momentum_research_lab.domain.primitives import TimestampNs


@dataclass(frozen=True, slots=True)
class DatasetQuery:
    dataset_id: DatasetId
    revision_id: DatasetRevisionId
    instrument_ids: tuple[InstrumentId, ...] = ()
    start_ns: TimestampNs | None = None
    end_ns: TimestampNs | None = None

    def __post_init__(self) -> None:
        if self.start_ns is not None and self.end_ns is not None:
            if self.end_ns.value < self.start_ns.value:
                raise ValueError("query end must not precede query start")


class MarketDataQueryService:
    """Read a pinned dataset revision or execute strict PIT revision selection."""

    def __init__(self, catalog: DatasetCatalog, parquet: ParquetStore) -> None:
        self.catalog = catalog
        self.parquet = parquet

    def manifest(self, query: DatasetQuery) -> DatasetManifest:
        matches = [
            item
            for item in self.catalog.revisions(query.dataset_id)
            if item.revision_id == query.revision_id
        ]
        if len(matches) != 1:
            raise LookupError("requested immutable dataset revision is unavailable")
        return self.catalog.get_manifest(matches[0])

    def snapshot(self, query: DatasetQuery) -> tuple[DailyBar, ...]:
        manifest = self.manifest(query)
        return self.parquet.read_files(
            manifest.parquet_files,
            instrument_ids=query.instrument_ids,
            start_ns=query.start_ns,
            end_ns=query.end_ns,
        )

    @staticmethod
    def strict_pit(
        candidates: tuple[PITCandidate[DailyBar], ...] | list[PITCandidate[DailyBar]],
        *,
        decision_ts_ns: TimestampNs,
        snapshot_cutoff_ns: TimestampNs,
        instrument_ids: tuple[InstrumentId, ...] = (),
        start_ns: TimestampNs | None = None,
        end_ns: TimestampNs | None = None,
    ) -> PITQueryResult[DailyBar]:
        return PointInTimeSelector.select(
            candidates,
            decision_ts_ns=decision_ts_ns,
            snapshot_cutoff_ns=snapshot_cutoff_ns,
            instrument_ids=instrument_ids,
            start_ns=start_ns,
            end_ns=end_ns,
        )
