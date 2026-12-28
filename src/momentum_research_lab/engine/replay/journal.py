"""Durable append-only JSONL event journal with a verified SHA-256 hash chain."""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from momentum_research_lab.data.storage.atomic_writer import SingleWriterLock
from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.engine.errors import JournalError, JournalIntegrityError
from momentum_research_lab.engine.events.identifiers import event_content_digest
from momentum_research_lab.engine.events.registry import EventRegistry
from momentum_research_lab.engine.replay.integrity import sha256_bytes
from momentum_research_lab.engine.replay.journal_records import (
    JournalRecord,
    JournalStatus,
)
from momentum_research_lab.engine.scheduler.ordering import EventOrderingKey
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


@dataclass(frozen=True, slots=True)
class JournalVerification:
    valid: bool
    record_count: int
    first_sequence: int | None
    last_sequence: int | None
    last_record_hash: str | None


class EventJournal:
    """Single-writer, fsync-on-append journal. Damaged tails are never silently ignored."""

    def __init__(self, path: str | Path, registry: EventRegistry) -> None:
        self.path = Path(path).expanduser().resolve()
        self.registry = registry
        self.lock_path = self.path.with_suffix(self.path.suffix + ".lock")
        self._cached_records: tuple[JournalRecord, ...] | None = None
        self._cached_signature: tuple[int, int] | None = None

    def append(
        self,
        event: EventEnvelope,
        status: JournalStatus,
        *,
        processing_sequence: int | None = None,
        source_provenance: Iterable[tuple[str, str]] = (),
        transition_metadata: Iterable[tuple[str, str]] = (),
        replay_id: str | None = None,
    ) -> JournalRecord:
        """Append one immutable lifecycle record and fsync it before returning."""
        if not isinstance(status, JournalStatus):
            raise TypeError("status must be a JournalStatus")
        provenance = tuple((str(key), str(value)) for key, value in source_provenance)
        metadata = tuple((str(key), str(value)) for key, value in transition_metadata)
        if status not in {JournalStatus.RECEIVED, JournalStatus.REJECTED}:
            self.registry.validate(event)
        with SingleWriterLock(self.lock_path):
            records = self._records_for_append()
            event_records = [item for item in records if item.event.event_id == event.event_id]
            digest_value = event_content_digest(event)
            if event_records and any(item.content_digest != digest_value for item in event_records):
                raise JournalError("event identity was reused with different journal content")
            prior_status = event_records[-1].status if event_records else None
            allowed = {
                None: {
                    JournalStatus.RECEIVED,
                    JournalStatus.ACCEPTED,
                    JournalStatus.DISPATCHED,
                    JournalStatus.FAILED,
                },
                JournalStatus.RECEIVED: {JournalStatus.VALIDATED, JournalStatus.REJECTED},
                JournalStatus.VALIDATED: {JournalStatus.ACCEPTED, JournalStatus.REJECTED},
                JournalStatus.ACCEPTED: {
                    JournalStatus.DISPATCHED,
                    JournalStatus.COMMITTED,
                    JournalStatus.REJECTED,
                    JournalStatus.FAILED,
                },
                JournalStatus.DISPATCHED: {
                    JournalStatus.DISPATCHED,
                    JournalStatus.COMMITTED,
                    JournalStatus.FAILED,
                },
                JournalStatus.FAILED: {
                    JournalStatus.DISPATCHED,
                    JournalStatus.COMMITTED,
                    JournalStatus.FAILED,
                },
                JournalStatus.COMMITTED: {
                    JournalStatus.RECEIVED,
                    JournalStatus.DISPATCHED,
                    JournalStatus.COMMITTED,
                },
                JournalStatus.REJECTED: set(),
            }
            if status not in allowed[prior_status]:
                raise JournalError(
                    "invalid event journal lifecycle transition",
                    context={
                        "event_id": str(event.event_id),
                        "previous_status": None if prior_status is None else prior_status.value,
                        "requested_status": status.value,
                    },
                )
            previous = records[-1].record_hash if records else None
            sequence = len(records) + 1
            ordering_key = None
            if event.barrier_ts_ns is not None and event.ingest_sequence is not None:
                ordering_key = EventOrderingKey.from_event(event)
            if (
                status
                in {
                    JournalStatus.ACCEPTED,
                    JournalStatus.DISPATCHED,
                    JournalStatus.COMMITTED,
                }
                and ordering_key is None
            ):
                raise JournalError(
                    "accepted or processed journal events require a complete ordering key"
                )
            base = {
                "schema_version": 1,
                "journal_sequence": sequence,
                "status": status.value,
                "event": event,
                "ordering_key": None if ordering_key is None else ordering_key.as_tuple(),
                "processing_sequence": processing_sequence,
                "source_provenance": provenance,
                "transition_metadata": metadata,
                "content_digest": digest_value,
                "previous_record_hash": previous,
                "replay_id": replay_id,
            }
            digest = sha256_bytes(canonical_json_bytes(base))
            record = JournalRecord(
                schema_version=1,
                journal_sequence=sequence,
                status=status,
                event=event,
                ordering_key=ordering_key,
                processing_sequence=processing_sequence,
                source_provenance=provenance,
                transition_metadata=metadata,
                content_digest=digest_value,
                previous_record_hash=previous,
                record_hash=digest,
                replay_id=replay_id,
            )
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = record.to_bytes() + b"\n"
            created = not self.path.exists()
            try:
                descriptor = os.open(self.path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
                try:
                    remaining = memoryview(payload)
                    while remaining:
                        written = os.write(descriptor, remaining)
                        if written <= 0:
                            raise OSError("journal append made no forward progress")
                        remaining = remaining[written:]
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
                if created:
                    directory_fd = os.open(
                        self.path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                    )
                    try:
                        os.fsync(directory_fd)
                    finally:
                        os.close(directory_fd)
            except OSError as exc:
                raise JournalError("failed to durably append event journal record") from exc
            self._cached_records = records + (record,)
            stat = self.path.stat()
            self._cached_signature = (stat.st_size, stat.st_mtime_ns)
            return record

    def _records_for_append(self) -> tuple[JournalRecord, ...]:
        try:
            stat = self.path.stat()
            signature = (stat.st_size, stat.st_mtime_ns)
        except FileNotFoundError:
            signature = None
        if self._cached_records is None or signature != self._cached_signature:
            return self.read_records()
        return self._cached_records

    def read_records(self) -> tuple[JournalRecord, ...]:
        """Read and fully verify sequence, event content, and the complete hash chain."""
        if not self.path.exists():
            self._cached_records = ()
            self._cached_signature = None
            return ()
        try:
            raw = self.path.read_bytes()
        except OSError as exc:
            raise JournalError("event journal could not be read") from exc
        if not raw:
            return ()
        if not raw.endswith(b"\n"):
            raise JournalIntegrityError("journal has a truncated trailing record")
        records: list[JournalRecord] = []
        previous_hash: str | None = None
        for expected_sequence, line in enumerate(raw.splitlines(), start=1):
            try:
                value = json.loads(line)
                if not isinstance(value, dict):
                    raise ValueError("journal line must contain a JSON object")
                record = JournalRecord.from_dict(value, self.registry)
                if record.journal_sequence != expected_sequence:
                    raise ValueError("journal sequence is missing, duplicated, or out of order")
                if record.previous_record_hash != previous_hash:
                    raise ValueError("journal previous-record hash does not match chain")
                if record.content_digest != event_content_digest(record.event):
                    raise ValueError("journal event content digest mismatch")
                expected_hash = sha256_bytes(canonical_json_bytes(record.hash_payload()))
                if record.record_hash != expected_hash:
                    raise ValueError("journal record checksum mismatch")
                if record.ordering_key is not None:
                    if EventOrderingKey.from_event(record.event) != record.ordering_key:
                        raise ValueError("journal ordering key does not match event envelope")
                elif record.status in {
                    JournalStatus.ACCEPTED,
                    JournalStatus.DISPATCHED,
                    JournalStatus.COMMITTED,
                }:
                    raise ValueError("accepted event is missing its ordering key")
            except Exception as exc:
                if isinstance(exc, JournalIntegrityError):
                    raise
                raise JournalIntegrityError(
                    "event journal integrity verification failed",
                    context={"journal_sequence": expected_sequence, "error": str(exc)},
                ) from exc
            records.append(record)
            previous_hash = record.record_hash
        result = tuple(records)
        stat = self.path.stat()
        self._cached_records = result
        self._cached_signature = (stat.st_size, stat.st_mtime_ns)
        return result

    def verify(self) -> JournalVerification:
        records = self.read_records()
        return JournalVerification(
            valid=True,
            record_count=len(records),
            first_sequence=1 if records else None,
            last_sequence=records[-1].journal_sequence if records else None,
            last_record_hash=records[-1].record_hash if records else None,
        )

    def accepted_records(self, *, after_journal_sequence: int = 0) -> tuple[JournalRecord, ...]:
        """Return first ACCEPTED records whose latest lifecycle state is not REJECTED."""
        if isinstance(after_journal_sequence, bool) or after_journal_sequence < 0:
            raise ValueError("after_journal_sequence must be nonnegative")
        latest: dict[str, JournalRecord] = {}
        first_accepted: dict[str, JournalRecord] = {}
        for record in self.read_records():
            event_id = str(record.event.event_id)
            if record.status is JournalStatus.ACCEPTED and event_id not in first_accepted:
                first_accepted[event_id] = record
            if event_id in first_accepted:
                latest[event_id] = record
        selected: list[JournalRecord] = []
        for event_id, latest_record in latest.items():
            if latest_record.status is JournalStatus.REJECTED:
                continue
            first_record = first_accepted[event_id]
            pending_before_boundary = latest_record.status in {
                JournalStatus.ACCEPTED,
                JournalStatus.DISPATCHED,
                JournalStatus.FAILED,
            }
            if (
                first_record.journal_sequence <= after_journal_sequence
                and latest_record.journal_sequence <= after_journal_sequence
                and not pending_before_boundary
            ):
                continue
            selected.append(first_record)
        return tuple(sorted(selected, key=lambda item: item.journal_sequence))

    def accepted_events(self, *, after_journal_sequence: int = 0) -> tuple[EventEnvelope, ...]:
        """Return accepted inputs, excluding events subsequently marked rejected."""
        if isinstance(after_journal_sequence, bool) or after_journal_sequence < 0:
            raise ValueError("after_journal_sequence must be nonnegative")
        return tuple(
            record.event
            for record in self.accepted_records(after_journal_sequence=after_journal_sequence)
        )

    def repair_trailing_partial_record(self) -> int:
        """Explicitly truncate only a non-newline-terminated tail; returns removed byte count."""
        if not self.path.exists():
            return 0
        with SingleWriterLock(self.lock_path):
            raw = self.path.read_bytes()
            if not raw or raw.endswith(b"\n"):
                return 0
            boundary = raw.rfind(b"\n") + 1
            removed = len(raw) - boundary
            with self.path.open("r+b") as stream:
                stream.truncate(boundary)
                stream.flush()
                os.fsync(stream.fileno())
            self.read_records()
            return removed
