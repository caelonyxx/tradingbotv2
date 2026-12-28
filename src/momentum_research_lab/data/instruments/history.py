"""Explicit point-in-time instrument metadata lookup results."""

from dataclasses import dataclass
from enum import StrEnum

from momentum_research_lab.data.instruments.registry import InstrumentRegistry
from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.instruments import InstrumentMetadataRecord
from momentum_research_lab.domain.primitives import TimestampNs


class MetadataLookupStatus(StrEnum):
    FOUND = "FOUND"
    NO_VALID_RECORD = "NO_VALID_RECORD"
    UNKNOWN_AVAILABILITY = "UNKNOWN_AVAILABILITY"
    NOT_YET_KNOWN = "NOT_YET_KNOWN"
    OUTSIDE_SNAPSHOT = "OUTSIDE_SNAPSHOT"
    RETRACTED = "RETRACTED"


@dataclass(frozen=True, slots=True)
class MetadataLookupResult:
    status: MetadataLookupStatus
    record: InstrumentMetadataRecord | None


def lookup_metadata_as_of(
    registry: InstrumentRegistry,
    instrument_id: InstrumentId,
    *,
    valid_at_ns: TimestampNs,
    decision_ts_ns: TimestampNs,
    snapshot_cutoff_ns: TimestampNs,
) -> MetadataLookupResult:
    """Explain why no historical metadata is available instead of substituting current data."""
    records = registry.list_revisions(instrument_id)
    valid = [
        item
        for item in records
        if item.valid_from_ns.value <= valid_at_ns.value
        and (item.valid_to_ns is None or valid_at_ns.value < item.valid_to_ns.value)
    ]
    if not valid:
        return MetadataLookupResult(MetadataLookupStatus.NO_VALID_RECORD, None)
    in_snapshot = [item for item in valid if item.as_of_ingest_ns.value <= snapshot_cutoff_ns.value]
    if not in_snapshot:
        return MetadataLookupResult(MetadataLookupStatus.OUTSIDE_SNAPSHOT, None)
    known = [item for item in in_snapshot if item.knowledge_ts_ns is not None]
    if not known:
        return MetadataLookupResult(MetadataLookupStatus.UNKNOWN_AVAILABILITY, None)
    visible = [
        item
        for item in known
        if item.knowledge_ts_ns is not None
        and item.knowledge_ts_ns.value <= decision_ts_ns.value
    ]
    if not visible:
        return MetadataLookupResult(MetadataLookupStatus.NOT_YET_KNOWN, None)
    eligible = registry.eligible_snapshots(
        instrument_id=instrument_id,
        valid_at_ns=valid_at_ns,
        decision_ts_ns=decision_ts_ns,
        snapshot_cutoff_ns=snapshot_cutoff_ns,
    )
    if not eligible:
        return MetadataLookupResult(MetadataLookupStatus.NO_VALID_RECORD, None)
    visible_records = [item.metadata for item in eligible]
    winner = max(
        visible_records,
        key=lambda item: (
            item.knowledge_ts_ns.value if item.knowledge_ts_ns is not None else -1,
            item.revision_seq,
        ),
    )
    if winner.retracted:
        return MetadataLookupResult(MetadataLookupStatus.RETRACTED, None)
    return MetadataLookupResult(MetadataLookupStatus.FOUND, winner)
