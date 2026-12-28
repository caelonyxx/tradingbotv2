"""Deterministic full and checkpoint replay over verified accepted journal inputs."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.domain.identifiers import RunId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine.errors import ReplayEngineError
from momentum_research_lab.engine.events.results import DispatchResult, DispatchStatus
from momentum_research_lab.engine.replay.integrity import sha256_bytes
from momentum_research_lab.engine.replay.journal import EventJournal
from momentum_research_lab.engine.replay.journal_records import JournalRecord, JournalStatus
from momentum_research_lab.engine.replay.state_snapshot import StateSnapshot
from momentum_research_lab.engine.scheduler.scheduler import EventScheduler, SchedulerStep
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


class ReplayMode(StrEnum):
    FULL = "FULL"
    CHECKPOINT = "CHECKPOINT"
    VERIFICATION = "VERIFICATION"
    PARTIAL_DIAGNOSTIC = "PARTIAL_DIAGNOSTIC"


@dataclass(frozen=True, slots=True)
class ReplayManifest:
    schema_version: int
    replay_id: RunId
    dataset_revision_ids: tuple[str, ...]
    journal_identity: str
    event_ordering_policy: str
    config_sha256: str
    software_version: str
    code_revision: str
    numerical_library_versions: tuple[tuple[str, str], ...]
    random_seed: int | None
    scheduler_version: str
    operator_versions: tuple[tuple[str, str], ...]
    checkpoint_origin: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.schema_version, bool) or self.schema_version != 1:
            raise ValueError("unsupported replay manifest schema version")
        if any(not isinstance(item, str) or not item for item in self.dataset_revision_ids):
            raise ValueError("replay dataset revision IDs must be nonempty strings")
        if len(self.dataset_revision_ids) != len(set(self.dataset_revision_ids)):
            raise ValueError("replay dataset revision IDs must be unique")
        if len(self.config_sha256) != 64 or any(
            char not in "0123456789abcdef" for char in self.config_sha256
        ):
            raise ValueError("replay configuration hash must be lowercase SHA-256")
        if len(self.journal_identity) != 64 or any(
            char not in "0123456789abcdef" for char in self.journal_identity
        ):
            raise ValueError("replay journal identity must be lowercase SHA-256")
        for version_group in (
            self.numerical_library_versions,
            self.operator_versions,
        ):
            names = [name for name, _ in version_group]
            if any(not name or not version for name, version in version_group):
                raise ValueError("replay version names and values must be nonempty")
            if len(names) != len(set(names)):
                raise ValueError("replay version names must be unique")
        if not self.event_ordering_policy.strip() or not self.scheduler_version.strip():
            raise ValueError("replay ordering and scheduler versions must be nonempty")
        if not self.software_version.strip() or not self.code_revision.strip():
            raise ValueError("replay software and code revisions must be nonempty")
        if self.random_seed is not None and (
            isinstance(self.random_seed, bool) or not isinstance(self.random_seed, int)
        ):
            raise ValueError("replay random seed must be an integer when supplied")

    def to_bytes(self) -> bytes:
        return canonical_json_bytes(self)


@dataclass(frozen=True, slots=True)
class ReplayReport:
    replay_id: RunId
    mode: ReplayMode
    manifest: ReplayManifest
    processed_event_count: int
    duplicate_event_count: int
    failed_event_count: int
    processed_event_ids: tuple[str, ...]
    final_state_sha256: str
    journal_last_sequence: int | None
    complete: bool
    expected_state_sha256: str | None = None
    parity_passed: bool | None = None


class ReplayEngine:
    """Coordinates journaling around the scheduler's synchronous state-commit callback."""

    def __init__(
        self,
        scheduler: EventScheduler,
        journal: EventJournal,
        commit: Callable[[DispatchResult], None],
        *,
        replay_id: RunId,
        dataset_revision_ids: tuple[str, ...],
        config_sha256: str,
        software_version: str,
        code_revision: str,
        numerical_library_versions: tuple[tuple[str, str], ...] = (),
        random_seed: int | None = None,
        operator_versions: tuple[tuple[str, str], ...] = (),
        checkpoint_origin: str | None = None,
        snapshot_provider: Callable[[], StateSnapshot] | None = None,
    ) -> None:
        self.scheduler = scheduler
        self.journal = journal
        self.commit_callback = commit
        self.replay_id = replay_id
        self.dataset_revision_ids = dataset_revision_ids
        self.config_sha256 = config_sha256
        self.software_version = software_version
        self.code_revision = code_revision
        self.numerical_library_versions = numerical_library_versions
        self.random_seed = random_seed
        self.operator_versions = operator_versions
        self.checkpoint_origin = checkpoint_origin
        self.snapshot_provider = snapshot_provider
        self._known_events: dict[str, EventEnvelope] = {}
        self._admission_duplicate_count = 0

    def accept(
        self,
        event: EventEnvelope,
        *,
        source_provenance: tuple[tuple[str, str], ...] = (),
    ) -> EventEnvelope:
        """Validate and durably record an input before admitting it to the scheduler."""
        assigned = event
        if event.ingest_sequence is None:
            assigned = EventEnvelope(
                event_id=event.event_id,
                event_type=event.event_type,
                source_id=event.source_id,
                ingest_ts_ns=event.ingest_ts_ns,
                schema_version=event.schema_version,
                payload=event.payload,
                source_sequence=event.source_sequence,
                exchange_ts_ns=event.exchange_ts_ns,
                recv_ts_ns=event.recv_ts_ns,
                source_priority=event.source_priority,
                source_record_ordinal=event.source_record_ordinal,
                ingest_sequence=self.scheduler.snapshot().next_ingest_sequence,
                derived_event_ordinal=event.derived_event_ordinal,
                available_at_ns=event.available_at_ns,
                barrier_ts_ns=event.barrier_ts_ns,
                idempotency_key=event.idempotency_key,
                correlation_id=event.correlation_id,
                causation_id=event.causation_id,
                producer_category=event.producer_category,
            )
        self.journal.append(
            assigned, JournalStatus.RECEIVED, source_provenance=source_provenance
        )
        try:
            self.scheduler.queue.registry.validate(assigned)
        except Exception:
            self.journal.append(
                assigned, JournalStatus.REJECTED, source_provenance=source_provenance
            )
            raise
        self.journal.append(
            assigned, JournalStatus.VALIDATED, source_provenance=source_provenance
        )
        self.journal.append(
            assigned, JournalStatus.ACCEPTED, source_provenance=source_provenance
        )
        try:
            self.scheduler.schedule(assigned)
        except Exception:
            self.journal.append(
                assigned, JournalStatus.FAILED, source_provenance=source_provenance
            )
            raise
        self._known_events[str(assigned.event_id)] = assigned
        return assigned

    def schedule_timer(
        self,
        timer_id: str,
        scheduled_at_ns: TimestampNs,
        *,
        source_priority: int = 0,
        recurrence_interval_ns: int | None = None,
        recurrence_count: int = 0,
    ) -> EventEnvelope:
        """Durably accept a timer before mutating queue or timer-manager state."""
        metadata = (
            ("timer_id", timer_id),
            ("scheduled_at_ns", str(scheduled_at_ns.value)),
            ("source_priority", str(source_priority)),
            (
                "recurrence_interval_ns",
                "" if recurrence_interval_ns is None else str(recurrence_interval_ns),
            ),
            ("recurrence_count", str(recurrence_count)),
        )
        accepted: list[EventEnvelope] = []

        def journal_accept(event: EventEnvelope) -> None:
            self.journal.append(
                event,
                JournalStatus.ACCEPTED,
                transition_metadata=metadata,
            )
            accepted.append(event)

        try:
            event = self.scheduler.schedule_timer(
                timer_id,
                scheduled_at_ns,
                source_priority=source_priority,
                recurrence_interval_ns=recurrence_interval_ns,
                recurrence_count=recurrence_count,
                before_commit=journal_accept,
            )
        except Exception:
            if accepted:
                self.journal.append(
                    accepted[0],
                    JournalStatus.FAILED,
                    transition_metadata=metadata,
                    replay_id=str(self.replay_id),
                )
            raise
        self._known_events[str(event.event_id)] = event
        return event

    def run(
        self,
        *,
        mode: ReplayMode = ReplayMode.FULL,
        after_journal_sequence: int = 0,
        through_timestamp_ns: TimestampNs | None = None,
        max_events: int | None = None,
        expected_state_sha256: str | None = None,
    ) -> ReplayReport:
        if isinstance(max_events, bool) or (max_events is not None and max_events < 1):
            raise ValueError("max_events must be positive when supplied")
        if mode is ReplayMode.FULL and after_journal_sequence != 0:
            raise ValueError("full replay must start at journal sequence zero")
        if mode is ReplayMode.CHECKPOINT and (
            after_journal_sequence < 0 or self.checkpoint_origin is None
        ):
            raise ValueError(
                "checkpoint replay requires a committed boundary and checkpoint origin"
            )
        if mode is ReplayMode.PARTIAL_DIAGNOSTIC:
            if max_events is None and through_timestamp_ns is None:
                raise ValueError("partial diagnostic replay requires an explicit boundary or limit")
        elif max_events is not None or through_timestamp_ns is not None:
            raise ValueError("bounded replay must use PARTIAL_DIAGNOSTIC mode")
        if mode is ReplayMode.VERIFICATION and expected_state_sha256 is None:
            raise ValueError("verification replay requires an expected state digest")
        records = self.journal.accepted_records(after_journal_sequence=after_journal_sequence)
        self._admission_duplicate_count = 0
        verification = self.journal.verify()
        manifest = ReplayManifest(
            schema_version=1,
            replay_id=self.replay_id,
            dataset_revision_ids=self.dataset_revision_ids,
            journal_identity=verification.last_record_hash or sha256_bytes(b""),
            event_ordering_policy="barrier_ts/source_priority/source_sequence/source_id/ordinal/ingest/derived",
            config_sha256=self.config_sha256,
            software_version=self.software_version,
            code_revision=self.code_revision,
            numerical_library_versions=self.numerical_library_versions,
            random_seed=self.random_seed,
            scheduler_version="stage-4.2",
            operator_versions=self.operator_versions,
            checkpoint_origin=self.checkpoint_origin,
        )
        for record in records:
            if self.scheduler.queue.contains(record.event.event_id):
                self._known_events[str(record.event.event_id)] = record.event
                continue
            try:
                self._schedule_record(record)
            except Exception:
                self.journal.append(
                    record.event,
                    JournalStatus.FAILED,
                    replay_id=str(self.replay_id),
                )
                raise
        processed: list[str] = []
        duplicates = self._admission_duplicate_count
        failures = 0
        while True:
            next_event = self.scheduler.queue.peek()
            if next_event is None:
                break
            if through_timestamp_ns is not None and (
                next_event.barrier_ts_ns is None
                or next_event.barrier_ts_ns.value > through_timestamp_ns.value
            ):
                break
            self._known_events[str(next_event.event_id)] = next_event
            try:
                step = self._process_one()
            except Exception:
                failures += 1
                raise
            if step is None:
                break
            processed.append(str(step.event.event_id))
            if step.dispatch.status is DispatchStatus.DUPLICATE:
                duplicates += 1
            if max_events is not None and len(processed) >= max_events:
                break
        state_snapshot = (
            self.snapshot_provider()
            if self.snapshot_provider is not None
            else StateSnapshot(1, self.scheduler.snapshot(), {}, {})
        )
        if state_snapshot.scheduler != self.scheduler.snapshot():
            raise ReplayEngineError("snapshot provider returned a stale scheduler snapshot")
        final_digest = sha256_bytes(state_snapshot.to_bytes())
        complete = self.scheduler.queue.peek() is None
        parity = None if expected_state_sha256 is None else final_digest == expected_state_sha256
        return ReplayReport(
            replay_id=self.replay_id,
            mode=mode,
            manifest=manifest,
            processed_event_count=len(processed),
            duplicate_event_count=duplicates,
            failed_event_count=failures,
            processed_event_ids=tuple(processed),
            final_state_sha256=final_digest,
            journal_last_sequence=verification.last_sequence,
            complete=complete,
            expected_state_sha256=expected_state_sha256,
            parity_passed=parity,
        )

    def _schedule_record(self, record: JournalRecord) -> None:
        event = record.event
        metadata = dict(record.transition_metadata)
        if event.event_type is EventType.TIMER_FIRED and metadata.get("timer_id"):
            recurrence_interval = metadata.get("recurrence_interval_ns") or None
            recreated = self.scheduler.schedule_timer(
                metadata["timer_id"],
                TimestampNs(int(metadata["scheduled_at_ns"])),
                source_priority=int(metadata["source_priority"]),
                recurrence_interval_ns=(
                    None if recurrence_interval is None else int(recurrence_interval)
                ),
                recurrence_count=int(metadata["recurrence_count"]),
            )
            if recreated.event_id != event.event_id:
                raise ReplayEngineError("replayed timer identity does not match journal identity")
            self._known_events[str(recreated.event_id)] = recreated
            return
        inserted = self.scheduler.schedule(event)
        self._known_events[str(event.event_id)] = event
        if not inserted:
            self._admission_duplicate_count += 1
            self.journal.append(
                event,
                JournalStatus.COMMITTED,
                processing_sequence=self.scheduler.clock.processed_event_count,
                transition_metadata=(("duplicate", "true"),),
                replay_id=str(self.replay_id),
            )

    def _process_one(self) -> SchedulerStep | None:
        event = self.scheduler.queue.peek()
        if event is None:
            return None

        def commit(dispatch: DispatchResult) -> None:
            current = self._known_events.get(str(dispatch.event_id), event)
            self.journal.append(
                current,
                JournalStatus.DISPATCHED,
                processing_sequence=self.scheduler.clock.processed_event_count + 1,
                replay_id=str(self.replay_id),
            )
            try:
                self.commit_callback(dispatch)
            except Exception:
                self.journal.append(
                    current,
                    JournalStatus.FAILED,
                    processing_sequence=self.scheduler.clock.processed_event_count + 1,
                    replay_id=str(self.replay_id),
                )
                raise
        try:
            step = self.scheduler.process_next(commit)
        except Exception:
            latest = [
                item
                for item in self.journal.read_records()
                if item.event.event_id == event.event_id
            ]
            if not latest or latest[-1].status not in {
                JournalStatus.FAILED,
                JournalStatus.COMMITTED,
                JournalStatus.REJECTED,
            }:
                self.journal.append(
                    event,
                    JournalStatus.FAILED,
                    processing_sequence=self.scheduler.clock.processed_event_count + 1,
                    replay_id=str(self.replay_id),
                )
            raise
        if step is not None:
            metadata = (
                (("duplicate", "true"),)
                if step.dispatch.status is DispatchStatus.DUPLICATE
                else ()
            )
            self.journal.append(
                step.event,
                JournalStatus.COMMITTED,
                processing_sequence=self.scheduler.clock.processed_event_count,
                transition_metadata=metadata,
                replay_id=str(self.replay_id),
            )
        for pending in self.scheduler.queue.snapshot().events:
            self._known_events[str(pending.event_id)] = pending
        return step
