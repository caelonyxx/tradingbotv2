"""Checkpoint discovery, integrity validation, fallback selection and restart planning."""

from __future__ import annotations

from dataclasses import dataclass

from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.engine.errors import RecoveryError
from momentum_research_lab.engine.events.dispatcher import EventBus
from momentum_research_lab.engine.events.idempotency import IdempotencyLedger
from momentum_research_lab.engine.replay.checkpoint import CheckpointBundle
from momentum_research_lab.engine.replay.checkpoint_store import CheckpointStore
from momentum_research_lab.engine.replay.compatibility import (
    ReplayCompatibility,
    validate_checkpoint_compatibility,
)
from momentum_research_lab.engine.replay.journal import EventJournal
from momentum_research_lab.engine.replay.journal_records import JournalStatus
from momentum_research_lab.engine.scheduler.event_queue import EventQueue
from momentum_research_lab.engine.scheduler.scheduler import EventScheduler


@dataclass(frozen=True, slots=True)
class RecoveryPlan:
    checkpoint: CheckpointBundle | None
    events_to_schedule: tuple[EventEnvelope, ...]
    journal_record_count: int
    used_full_replay: bool
    rejected_checkpoint_ids: tuple[str, ...] = ()
    rejected_checkpoint_reasons: tuple[tuple[str, str], ...] = ()

    def restore_scheduler(self, event_bus: EventBus) -> EventScheduler:
        if self.checkpoint is None:
            raise RecoveryError("full replay recovery requires a fresh scheduler")
        snapshot = self.checkpoint.snapshot.scheduler
        event_bus.ledger = IdempotencyLedger.restore(snapshot.idempotency)
        queue = EventQueue(event_bus.registry, snapshot=snapshot.queue)
        return EventScheduler(event_bus, queue, snapshot=snapshot)


class RecoveryManager:
    """Select the newest valid compatible checkpoint, falling back without hiding damage."""

    def __init__(self, store: CheckpointStore, journal: EventJournal) -> None:
        self.store = store
        self.journal = journal

    def recover(
        self,
        expected: ReplayCompatibility,
        *,
        allow_full_replay: bool = True,
    ) -> RecoveryPlan:
        records = self.journal.read_records()
        rejected: list[tuple[str, str]] = []
        candidates: list[tuple[int, str, CheckpointBundle]] = []
        for checkpoint_id in self.store.checkpoint_ids():
            try:
                bundle = self.store.load(checkpoint_id)
                validate_checkpoint_compatibility(bundle.manifest, expected)
                boundary = bundle.manifest.last_committed_journal_sequence
                if boundary > len(records):
                    raise RecoveryError(
                        "checkpoint journal boundary is beyond verified journal tail"
                    )
                if boundary:
                    committed = records[boundary - 1]
                    if (
                        committed.status is not JournalStatus.COMMITTED
                        or committed.event.event_id != bundle.manifest.last_committed_event_id
                    ):
                        raise RecoveryError(
                            "checkpoint does not reference a committed journal boundary"
                        )
                candidates.append((boundary, checkpoint_id, bundle))
            except Exception as exc:
                rejected.append((checkpoint_id, f"{type(exc).__name__}: {exc}"))
        if candidates:
            _, _, selected = max(candidates, key=lambda item: (item[0], item[1]))
            boundary = selected.manifest.last_committed_journal_sequence
            later_events = self.journal.accepted_events(after_journal_sequence=boundary)
            return RecoveryPlan(
                selected,
                later_events,
                len(records),
                False,
                tuple(sorted(item[0] for item in rejected)),
                tuple(sorted(rejected)),
            )
        if not allow_full_replay:
            raise RecoveryError(
                "no valid compatible checkpoint is available",
                context={
                    "rejected_checkpoint_ids": [item[0] for item in rejected],
                    "rejected_checkpoint_reasons": rejected,
                },
            )
        return RecoveryPlan(
            None,
            self.journal.accepted_events(),
            len(records),
            True,
            tuple(sorted(item[0] for item in rejected)),
            tuple(sorted(rejected)),
        )
