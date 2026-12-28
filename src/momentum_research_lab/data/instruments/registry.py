"""Immutable, time-versioned instrument registry and strict as-of lookup."""

from __future__ import annotations

from dataclasses import replace
from urllib.parse import quote

from momentum_research_lab.data.adapters.binance.exchange_info import InstrumentMetadataSnapshot
from momentum_research_lab.data.instruments.snapshots import (
    InstrumentSnapshotDocument,
    from_exchange_info,
    snapshot_from_bytes,
)
from momentum_research_lab.data.storage.atomic_writer import AtomicFileWriter
from momentum_research_lab.data.storage.paths import StorageLayout
from momentum_research_lab.data.storage.raw_store import RawStore
from momentum_research_lab.domain.enums import InstrumentStatus
from momentum_research_lab.domain.identifiers import InstrumentId, SourceId, VenueId
from momentum_research_lab.domain.instruments import InstrumentIdentity, InstrumentMetadataRecord
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.hashing import sha256_bytes
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


class InstrumentRegistry:
    """Persist immutable snapshots and resolve identity/metadata with explicit PIT cutoffs."""

    def __init__(
        self,
        layout: StorageLayout,
        *,
        writer: AtomicFileWriter | None = None,
        raw_store: RawStore | None = None,
    ) -> None:
        self.layout = layout
        self.writer = writer or AtomicFileWriter(layout)
        self.raw_store = raw_store or RawStore(layout)
        self.layout.ensure()
        self.layout.resolve("instruments").mkdir(parents=True, exist_ok=True)

    def register_exchange_snapshot(
        self,
        identity: InstrumentIdentity,
        snapshot: InstrumentMetadataSnapshot,
        *,
        source_id: SourceId,
        revision_seq: int,
        supersedes_revision_id: str | None = None,
    ) -> InstrumentSnapshotDocument:
        raw_reference = self.raw_store.put_bytes(
            snapshot.raw_response,
            source_id=source_id,
            acquired_at_ns=snapshot.retrieved_at_ns,
            retrieval_method="binance_spot_exchange_info",
            checksum_status="VERIFIED",
            source_url=f"https://api.binance.com/api/v3/exchangeInfo?symbol={snapshot.symbol}",
            metadata=(("source_documentation_commit", snapshot.source_documentation_commit),),
        )
        existing = self.list_snapshots(identity.instrument_id)
        if existing:
            latest = max(existing, key=lambda item: item.metadata.revision_seq)
            if latest.identity != identity:
                same_instrument = (
                    latest.identity.venue_id == identity.venue_id
                    and latest.identity.canonical_symbol == identity.canonical_symbol
                    and latest.identity.base_currency == identity.base_currency
                    and latest.identity.quote_currency == identity.quote_currency
                )
                if not same_instrument or latest.identity.venue_symbol == identity.venue_symbol:
                    raise ValueError(
                        "canonical instrument identity changed beyond a venue-symbol mapping"
                    )
                observed_change_ns = snapshot.retrieved_at_ns
                if observed_change_ns.value <= latest.metadata.valid_from_ns.value:
                    raise ValueError("symbol mapping change must occur after the prior valid-from")
                closure_digest = sha256_bytes(
                    canonical_json_bytes(
                        {
                            "prior_revision_id": latest.metadata.revision_id,
                            "new_venue_symbol": identity.venue_symbol,
                            "observed_change_ns": observed_change_ns.value,
                        }
                    )
                )
                closure = replace(
                    latest,
                    metadata=replace(
                        latest.metadata,
                        valid_to_ns=observed_change_ns,
                        as_of_ingest_ns=observed_change_ns,
                        knowledge_ts_ns=observed_change_ns,
                        physical_ingested_at_ns=observed_change_ns,
                        revision_id=f"meta-closure-{closure_digest}",
                        revision_seq=latest.metadata.revision_seq + 1,
                        supersedes_revision_id=latest.metadata.revision_id,
                        current_eligible=False,
                    ),
                )
                self.register_snapshot(closure)
                revision_seq = max(revision_seq, closure.metadata.revision_seq + 1)
                supersedes_revision_id = closure.metadata.revision_id
            elif supersedes_revision_id is None:
                same_revision = any(
                    item.metadata.revision_id
                    == from_exchange_info(
                        identity,
                        snapshot,
                        source_id=source_id,
                        raw_response_path=raw_reference.relative_path,
                        revision_seq=revision_seq,
                    ).metadata.revision_id
                    for item in existing
                )
                if not same_revision:
                    supersedes_revision_id = latest.metadata.revision_id
        document = from_exchange_info(
            identity,
            snapshot,
            source_id=source_id,
            raw_response_path=raw_reference.relative_path,
            revision_seq=revision_seq,
            supersedes_revision_id=supersedes_revision_id,
        )
        self.register_snapshot(document)
        return document

    def register_snapshot(self, document: InstrumentSnapshotDocument) -> str:
        self._validate_identity_collision(document)
        existing = self.list_snapshots(document.identity.instrument_id)
        same_revision = [
            item for item in existing
            if item.metadata.revision_id == document.metadata.revision_id
        ]
        if same_revision:
            if same_revision[0] != document:
                raise ValueError("metadata revision ID already exists with different content")
        elif existing:
            latest = max(existing, key=lambda item: item.metadata.revision_seq)
            if document.metadata.supersedes_revision_id != latest.metadata.revision_id:
                raise ValueError("new metadata revision must supersede the latest revision")
            if document.metadata.revision_seq <= latest.metadata.revision_seq:
                raise ValueError("metadata revision sequence must increase monotonically")
        path = self._snapshot_path(document)
        result = self.writer.write_bytes(path, document.to_bytes())
        return result.relative_path

    def list_snapshots(
        self, instrument_id: InstrumentId | None = None
    ) -> tuple[InstrumentSnapshotDocument, ...]:
        root = self.layout.resolve("instruments")
        documents = []
        for path in sorted(root.rglob("*.json")):
            if path.is_symlink() or not path.is_file():
                continue
            document = snapshot_from_bytes(path.read_bytes())
            if instrument_id is None or document.identity.instrument_id == instrument_id:
                documents.append(document)
        return tuple(
            sorted(
                documents,
                key=lambda item: (
                    str(item.identity.instrument_id),
                    item.metadata.knowledge_ts_ns.value
                    if item.metadata.knowledge_ts_ns is not None
                    else -1,
                    item.metadata.revision_seq,
                    item.metadata.revision_id,
                ),
            )
        )

    def list_revisions(self, instrument_id: InstrumentId) -> tuple[InstrumentMetadataRecord, ...]:
        return tuple(item.metadata for item in self.list_snapshots(instrument_id))

    def close_identity_mapping(
        self,
        instrument_id: InstrumentId,
        *,
        valid_to_ns: TimestampNs,
        observed_at_ns: TimestampNs,
        revision_seq: int,
        evidence_reference: str,
        delisted: bool = False,
    ) -> InstrumentSnapshotDocument:
        """Close a mapping only when an explicit source evidence reference is supplied."""
        if not evidence_reference.strip():
            raise ValueError("identity closure requires a source evidence reference")
        existing = self.list_snapshots(instrument_id)
        if not existing:
            raise LookupError("cannot close an unknown instrument identity")
        latest = max(existing, key=lambda item: item.metadata.revision_seq)
        if valid_to_ns.value <= latest.metadata.valid_from_ns.value:
            raise ValueError("mapping valid_to_ns must be after valid_from_ns")
        if revision_seq <= latest.metadata.revision_seq:
            raise ValueError("metadata revision sequence must increase monotonically")
        digest = sha256_bytes(
            canonical_json_bytes(
                {
                    "prior_revision_id": latest.metadata.revision_id,
                    "valid_to_ns": valid_to_ns.value,
                    "observed_at_ns": observed_at_ns.value,
                    "evidence_reference": evidence_reference,
                    "delisted": delisted,
                }
            )
        )
        closed_record = replace(
            latest.metadata,
            valid_to_ns=valid_to_ns,
            as_of_ingest_ns=observed_at_ns,
            knowledge_ts_ns=observed_at_ns,
            physical_ingested_at_ns=observed_at_ns,
            revision_id=f"meta-closure-{digest}",
            revision_seq=revision_seq,
            supersedes_revision_id=latest.metadata.revision_id,
            delisted_at_ns=valid_to_ns if delisted else latest.metadata.delisted_at_ns,
            current_eligible=False,
            status=InstrumentStatus.DELISTED if delisted else latest.metadata.status,
            historical_evidence=True,
            validity_evidence_reference=evidence_reference,
        )
        document = replace(latest, metadata=closed_record)
        self.register_snapshot(document)
        return document

    def resolve_identity(
        self,
        venue_id: VenueId,
        venue_symbol: str,
        *,
        valid_at_ns: TimestampNs,
        decision_ts_ns: TimestampNs,
        snapshot_cutoff_ns: TimestampNs,
    ) -> InstrumentIdentity | None:
        matches = [
            item
            for item in self.eligible_snapshots(
                valid_at_ns=valid_at_ns,
                decision_ts_ns=decision_ts_ns,
                snapshot_cutoff_ns=snapshot_cutoff_ns,
            )
            if item.identity.venue_id == venue_id
            and item.identity.venue_symbol == venue_symbol
        ]
        if not matches:
            return None
        winner = max(
            matches,
            key=lambda item: (
                item.metadata.knowledge_ts_ns.value
                if item.metadata.knowledge_ts_ns is not None
                else -1,
                item.metadata.revision_seq,
            ),
        )
        return None if winner.metadata.retracted else winner.identity

    def eligible_snapshots(
        self,
        *,
        valid_at_ns: TimestampNs,
        decision_ts_ns: TimestampNs,
        snapshot_cutoff_ns: TimestampNs,
        instrument_id: InstrumentId | None = None,
    ) -> tuple[InstrumentSnapshotDocument, ...]:
        """Apply knowledge/snapshot cutoffs, closure suppression, then valid-time filtering."""
        documents = self.list_snapshots(instrument_id)
        visible = [
            item
            for item in documents
            if item.metadata.knowledge_ts_ns is not None
            and item.metadata.knowledge_ts_ns.value <= decision_ts_ns.value
            and item.metadata.as_of_ingest_ns.value <= snapshot_cutoff_ns.value
        ]
        by_revision = {item.metadata.revision_id: item for item in visible}
        suppressed: set[str] = set()
        for item in visible:
            record = item.metadata
            if record.valid_to_ns is None or valid_at_ns.value < record.valid_to_ns.value:
                continue
            ancestor_id = record.supersedes_revision_id
            while ancestor_id is not None and ancestor_id in by_revision:
                if ancestor_id in suppressed:
                    break
                suppressed.add(ancestor_id)
                ancestor_id = by_revision[ancestor_id].metadata.supersedes_revision_id
        return tuple(
            item
            for item in visible
            if item.metadata.revision_id not in suppressed
            and item.metadata.valid_from_ns.value <= valid_at_ns.value
            and (
                item.metadata.valid_to_ns is None
                or valid_at_ns.value < item.metadata.valid_to_ns.value
            )
        )

    def lookup(
        self,
        instrument_id: InstrumentId,
        *,
        valid_at_ns: TimestampNs,
        decision_ts_ns: TimestampNs,
        snapshot_cutoff_ns: TimestampNs,
    ) -> InstrumentMetadataRecord | None:
        candidates = [
            item.metadata
            for item in self.eligible_snapshots(
                valid_at_ns=valid_at_ns,
                decision_ts_ns=decision_ts_ns,
                snapshot_cutoff_ns=snapshot_cutoff_ns,
                instrument_id=instrument_id,
            )
        ]
        if not candidates:
            return None
        winner = max(
            candidates,
            key=lambda item: (
                item.knowledge_ts_ns.value if item.knowledge_ts_ns is not None else -1,
                item.revision_seq,
            ),
        )
        return None if winner.retracted else winner

    def _validate_identity_collision(self, candidate: InstrumentSnapshotDocument) -> None:
        new_identity = candidate.identity
        new_record = candidate.metadata
        latest_by_identity: dict[InstrumentIdentity, InstrumentSnapshotDocument] = {}
        for existing in self.list_snapshots():
            prior = latest_by_identity.get(existing.identity)
            if prior is None or existing.metadata.revision_seq > prior.metadata.revision_seq:
                latest_by_identity[existing.identity] = existing
        for existing in latest_by_identity.values():
            identity = existing.identity
            record = existing.metadata
            if identity == new_identity:
                continue
            overlaps = self._intervals_overlap(
                record.valid_from_ns,
                record.valid_to_ns,
                new_record.valid_from_ns,
                new_record.valid_to_ns,
            )
            if identity.instrument_id == new_identity.instrument_id and overlaps:
                raise ValueError("canonical instrument identity mappings overlap")
            if (
                identity.venue_id == new_identity.venue_id
                and identity.venue_symbol == new_identity.venue_symbol
                and identity.instrument_id != new_identity.instrument_id
                and overlaps
            ):
                raise ValueError("venue symbol collision across overlapping instrument identities")

    @staticmethod
    def _eligible(
        record: InstrumentMetadataRecord,
        *,
        valid_at_ns: TimestampNs,
        decision_ts_ns: TimestampNs,
        snapshot_cutoff_ns: TimestampNs,
    ) -> bool:
        if record.valid_from_ns.value > valid_at_ns.value:
            return False
        if record.valid_to_ns is not None and valid_at_ns.value >= record.valid_to_ns.value:
            return False
        if record.knowledge_ts_ns is None:
            return False
        if record.knowledge_ts_ns.value > decision_ts_ns.value:
            return False
        return record.as_of_ingest_ns.value <= snapshot_cutoff_ns.value

    @staticmethod
    def _intervals_overlap(
        left_start: TimestampNs,
        left_end: TimestampNs | None,
        right_start: TimestampNs,
        right_end: TimestampNs | None,
    ) -> bool:
        left_stop = left_end.value if left_end is not None else 2**63 - 1
        right_stop = right_end.value if right_end is not None else 2**63 - 1
        return left_start.value < right_stop and right_start.value < left_stop

    @staticmethod
    def _snapshot_path(document: InstrumentSnapshotDocument) -> str:
        identity = document.identity
        return (
            "instruments/"
            f"venue={quote(str(identity.venue_id), safe='-_.')}/"
            f"instrument={quote(str(identity.instrument_id), safe='-_.')}/"
            f"revision={quote(document.metadata.revision_id, safe='-_.')}.json"
        )
