"""Journal, replay, checkpoint and restart-recovery contract tests."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from pathlib import Path

import pytest

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.events import EVENT_ENVELOPE_SCHEMA_VERSION, EventEnvelope
from momentum_research_lab.domain.identifiers import EventId, ExperimentId, RunId, SourceId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine import replay
from momentum_research_lab.engine.errors import (
    CheckpointCompatibilityError,
    CheckpointError,
    EventSchemaError,
    JournalError,
    JournalIntegrityError,
    RecoveryError,
    ReplayEngineError,
)
from momentum_research_lab.engine.events.dispatcher import EventBus
from momentum_research_lab.engine.events.handlers import HandlerRegistration
from momentum_research_lab.engine.events.payloads import SystemPayload, TimerPayload
from momentum_research_lab.engine.events.registry import build_default_event_registry
from momentum_research_lab.engine.events.results import HandlerResult
from momentum_research_lab.engine.replay.integrity import sha256_bytes, verify_sha256
from momentum_research_lab.engine.scheduler import EventQueue, EventScheduler
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes

CONFIG_HASH = hashlib.sha256(b"test-config").hexdigest()
DATASET_REVISIONS = ("dataset-revision-1",)
COMPONENT_VERSIONS = (("scheduler", 1), ("state", 1))


def make_event(event_id: str, timestamp: int, *, ingest_sequence: int = 0) -> EventEnvelope:
    return EventEnvelope(
        event_id=EventId(event_id),
        event_type=EventType.REPLAY_STARTED,
        source_id=SourceId("replay-tests"),
        ingest_ts_ns=TimestampNs(timestamp),
        schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
        payload=SystemPayload("replay"),
        ingest_sequence=ingest_sequence,
        available_at_ns=TimestampNs(timestamp),
        barrier_ts_ns=TimestampNs(timestamp),
        producer_category="system",
    )


def make_bus(registry):
    bus = EventBus(registry)
    bus.register_handler(
        HandlerRegistration(
            "replay-test-handler",
            frozenset({EventType.REPLAY_STARTED, EventType.TIMER_FIRED}),
            0,
            lambda _: HandlerResult("replay-test-handler"),
        )
    )
    return bus


def make_scheduler(registry):
    bus = make_bus(registry)
    return EventScheduler(bus, EventQueue(registry)), bus


def make_engine(
    scheduler,
    journal,
    applied,
    replay_id: str,
    *,
    checkpoint_origin: str | None = None,
    snapshot_provider=None,
):
    return replay.ReplayEngine(
        scheduler,
        journal,
        lambda result: applied.append(str(result.event_id)),
        replay_id=RunId(replay_id),
        dataset_revision_ids=DATASET_REVISIONS,
        config_sha256=CONFIG_HASH,
        software_version="test",
        code_revision="abc123",
        checkpoint_origin=checkpoint_origin,
        snapshot_provider=snapshot_provider,
    )


def make_snapshot(scheduler, application_state=None):
    return replay.StateSnapshot(
        schema_version=1,
        scheduler=scheduler.snapshot(),
        application_state={} if application_state is None else application_state,
        operator_states={},
    )


def make_store(tmp_path: Path, registry):
    return replay.CheckpointStore(tmp_path / "data", registry)


def make_compatibility():
    return replay.ReplayCompatibility(
        config_sha256=CONFIG_HASH,
        dataset_revision_ids=DATASET_REVISIONS,
        supported_component_schema_versions=COMPONENT_VERSIONS,
        code_revision="abc123",
        require_exact_code_revision=True,
    )


def test_event_envelope_round_trips_through_explicit_payload_registry() -> None:
    registry = build_default_event_registry()
    event = make_event("codec-event", 10)
    assert replay.event_from_primitive(replay.event_to_primitive(event), registry) == event


def test_journal_appends_lifecycle_records_and_verifies_hash_chain(tmp_path: Path) -> None:
    registry = build_default_event_registry()
    journal = replay.EventJournal(tmp_path / "events.jsonl", registry)
    event = make_event("journal-event", 10)
    journal.append(
        event,
        replay.JournalStatus.RECEIVED,
        source_provenance=(("feed", "fixture"),),
    )
    journal.append(event, replay.JournalStatus.VALIDATED)
    journal.append(event, replay.JournalStatus.ACCEPTED)
    journal.append(event, replay.JournalStatus.DISPATCHED, processing_sequence=1)
    journal.append(event, replay.JournalStatus.COMMITTED, processing_sequence=1)
    verification = journal.verify()
    assert verification.valid
    assert verification.record_count == 5
    assert verification.last_sequence == 5
    assert journal.accepted_events() == (event,)
    assert journal.read_records()[0].source_provenance == (("feed", "fixture"),)


def test_journal_rejects_event_identity_reuse_with_changed_content(tmp_path: Path) -> None:
    journal = replay.EventJournal(tmp_path / "events.jsonl", build_default_event_registry())
    journal.append(make_event("same-id", 10), replay.JournalStatus.ACCEPTED)
    with pytest.raises(JournalError):
        journal.append(make_event("same-id", 11), replay.JournalStatus.DISPATCHED)


def test_journal_detects_hash_mismatch_and_truncated_tail(tmp_path: Path) -> None:
    journal = replay.EventJournal(tmp_path / "events.jsonl", build_default_event_registry())
    journal.append(make_event("integrity-event", 10), replay.JournalStatus.ACCEPTED)
    content = journal.path.read_bytes()
    journal.path.write_bytes(content.replace(b'"status":"ACCEPTED"', b'"status":"REJECTED"', 1))
    with pytest.raises(JournalIntegrityError):
        journal.verify()
    journal.path.write_bytes(content + b'{"partial":')
    with pytest.raises(JournalIntegrityError):
        journal.verify()
    assert journal.repair_trailing_partial_record() == len(b'{"partial":')
    assert journal.verify().record_count == 1


def test_journal_rejects_invalid_lifecycle_transition(tmp_path: Path) -> None:
    journal = replay.EventJournal(tmp_path / "events.jsonl", build_default_event_registry())
    event = make_event("bad-transition", 10)
    journal.append(event, replay.JournalStatus.RECEIVED)
    with pytest.raises(JournalError):
        journal.append(event, replay.JournalStatus.COMMITTED)


def test_scheduler_snapshot_uses_explicit_typed_round_trip() -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    scheduler.schedule(make_event("pending-snapshot", 10))
    snapshot = make_snapshot(scheduler, {"observations": [1, 2, 3]})
    restored = replay.StateSnapshot.from_bytes(snapshot.to_bytes(), registry)
    assert restored == snapshot


def test_checkpoint_is_published_and_verified_atomically(tmp_path: Path) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    store = make_store(tmp_path, registry)
    snapshot = make_snapshot(scheduler)
    bundle = store.create(
        snapshot,
        run_id=RunId("checkpoint-run"),
        experiment_id=None,
        last_committed_journal_sequence=0,
        last_committed_event_id=None,
        config_sha256=CONFIG_HASH,
        dataset_revision_ids=DATASET_REVISIONS,
        code_revision="abc123",
        component_schema_versions=COMPONENT_VERSIONS,
    )
    loaded = store.load(bundle.manifest.checkpoint_id)
    assert loaded.snapshot == snapshot
    assert loaded.manifest_sha256 == bundle.manifest_sha256


def test_checkpoint_rejects_corrupted_snapshot_and_uncommitted_bundle(tmp_path: Path) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    store = make_store(tmp_path, registry)
    bundle = store.create(
        make_snapshot(scheduler),
        run_id=RunId("checkpoint-run"),
        experiment_id=None,
        last_committed_journal_sequence=0,
        last_committed_event_id=None,
        config_sha256=CONFIG_HASH,
        dataset_revision_ids=DATASET_REVISIONS,
        code_revision="abc123",
        component_schema_versions=COMPONENT_VERSIONS,
    )
    path = store.root / bundle.manifest.checkpoint_id / "snapshot.json"
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(CheckpointError):
        store.load(bundle.manifest.checkpoint_id)


def test_checkpoint_requires_a_verified_committed_journal_boundary(tmp_path: Path) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    store = make_store(tmp_path, registry)
    with pytest.raises(CheckpointError):
        store.create(
            make_snapshot(scheduler),
            run_id=RunId("checkpoint-run"),
            experiment_id=None,
            last_committed_journal_sequence=1,
            last_committed_event_id=EventId("not-committed"),
            config_sha256=CONFIG_HASH,
            dataset_revision_ids=DATASET_REVISIONS,
            code_revision="abc123",
            component_schema_versions=COMPONENT_VERSIONS,
        )


def test_replay_engine_journals_acceptance_dispatch_and_commit(tmp_path: Path) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    journal = replay.EventJournal(tmp_path / "events.jsonl", registry)
    applied: list[str] = []
    engine = make_engine(scheduler, journal, applied, "replay-one")
    accepted = engine.accept(make_event("replay-event", 10))
    assert accepted.ingest_sequence == 0
    report = engine.run()
    assert report.mode is replay.ReplayMode.FULL
    assert report.processed_event_count == 1
    assert report.complete
    assert applied == ["replay-event"]
    assert [item.status for item in journal.read_records()] == [
        replay.JournalStatus.RECEIVED,
        replay.JournalStatus.VALIDATED,
        replay.JournalStatus.ACCEPTED,
        replay.JournalStatus.DISPATCHED,
        replay.JournalStatus.COMMITTED,
    ]


def test_full_replay_and_checkpoint_replay_produce_identical_logical_state(
    tmp_path: Path,
) -> None:
    registry = build_default_event_registry()
    journal = replay.EventJournal(tmp_path / "events.jsonl", registry)
    first_scheduler, _ = make_scheduler(registry)
    applied_first: list[str] = []
    first_engine = make_engine(first_scheduler, journal, applied_first, "initial-run")
    first_engine.accept(make_event("event-one", 10))
    first_engine.run()

    committed_sequence = journal.verify().last_sequence
    assert committed_sequence is not None
    store = make_store(tmp_path, registry)
    snapshot = make_snapshot(first_scheduler, {"applied": applied_first.copy()})
    checkpoint = store.create(
        snapshot,
        run_id=RunId("checkpoint-run"),
        experiment_id=None,
        last_committed_journal_sequence=committed_sequence,
        last_committed_event_id=EventId("event-one"),
        config_sha256=CONFIG_HASH,
        dataset_revision_ids=DATASET_REVISIONS,
        code_revision="abc123",
        component_schema_versions=COMPONENT_VERSIONS,
        journal=journal,
    )

    first_engine.accept(make_event("event-two", 20, ingest_sequence=1))
    compatibility = make_compatibility()
    recovery = replay.RecoveryManager(store, journal).recover(compatibility)
    assert recovery.checkpoint is not None
    assert recovery.checkpoint.manifest.checkpoint_id == checkpoint.manifest.checkpoint_id
    restored_bus = make_bus(registry)
    restored_scheduler = recovery.restore_scheduler(restored_bus)
    applied_resumed = list(recovery.checkpoint.snapshot.application_state["applied"])
    resumed_engine = make_engine(
        restored_scheduler,
        journal,
        applied_resumed,
        "resumed-run",
        checkpoint_origin=checkpoint.manifest.checkpoint_id,
        snapshot_provider=lambda: make_snapshot(
            restored_scheduler, {"applied": applied_resumed.copy()}
        ),
    )
    resumed_report = resumed_engine.run(
        mode=replay.ReplayMode.CHECKPOINT,
        after_journal_sequence=committed_sequence,
    )
    assert resumed_report.processed_event_count == 1
    assert applied_resumed == ["event-one", "event-two"]

    full_scheduler, _ = make_scheduler(registry)
    applied_full: list[str] = []
    full_engine = make_engine(
        full_scheduler,
        journal,
        applied_full,
        "full-run",
        snapshot_provider=lambda: make_snapshot(full_scheduler, {"applied": applied_full.copy()}),
    )
    full_report = full_engine.run(mode=replay.ReplayMode.FULL)
    assert full_report.processed_event_count == 2
    assert applied_full == applied_resumed
    assert full_scheduler.snapshot() == restored_scheduler.snapshot()
    assert full_report.final_state_sha256 == resumed_report.final_state_sha256


def test_recovery_rejects_incompatible_configuration_and_can_full_replay(
    tmp_path: Path,
) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    journal = replay.EventJournal(tmp_path / "events.jsonl", registry)
    store = make_store(tmp_path, registry)
    store.create(
        make_snapshot(scheduler),
        run_id=RunId("checkpoint-run"),
        experiment_id=None,
        last_committed_journal_sequence=0,
        last_committed_event_id=None,
        config_sha256=CONFIG_HASH,
        dataset_revision_ids=DATASET_REVISIONS,
        code_revision="abc123",
        component_schema_versions=COMPONENT_VERSIONS,
    )
    incompatible = replay.ReplayCompatibility(
        config_sha256=hashlib.sha256(b"other-config").hexdigest(),
        dataset_revision_ids=DATASET_REVISIONS,
        supported_component_schema_versions=COMPONENT_VERSIONS,
    )
    plan = replay.RecoveryManager(store, journal).recover(incompatible)
    assert plan.used_full_replay
    assert len(plan.rejected_checkpoint_ids) == 1
    with pytest.raises(RecoveryError):
        replay.RecoveryManager(store, journal).recover(incompatible, allow_full_replay=False)


def test_failed_state_commit_is_retryable_and_never_marked_committed(tmp_path: Path) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    journal = replay.EventJournal(tmp_path / "events.jsonl", registry)
    attempts = 0
    applied: list[str] = []

    def commit(result):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("transient state-store failure")
        applied.append(str(result.event_id))

    engine = replay.ReplayEngine(
        scheduler,
        journal,
        commit,
        replay_id=RunId("retry-run"),
        dataset_revision_ids=DATASET_REVISIONS,
        config_sha256=CONFIG_HASH,
        software_version="test",
        code_revision="abc123",
    )
    engine.accept(make_event("retry-event", 10))
    with pytest.raises(RuntimeError):
        engine.run()
    assert journal.read_records()[-1].status is replay.JournalStatus.FAILED
    report = engine.run()
    assert report.processed_event_count == 1
    assert applied == ["retry-event"]
    assert journal.read_records()[-1].status is replay.JournalStatus.COMMITTED


def test_partial_diagnostic_replay_is_explicitly_incomplete(tmp_path: Path) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    journal = replay.EventJournal(tmp_path / "events.jsonl", registry)
    applied: list[str] = []
    engine = make_engine(scheduler, journal, applied, "partial-run")
    engine.accept(make_event("partial-one", 10))
    engine.accept(make_event("partial-two", 20, ingest_sequence=1))
    report = engine.run(mode=replay.ReplayMode.PARTIAL_DIAGNOSTIC, max_events=1)
    assert report.processed_event_count == 1
    assert report.complete is False
    assert report.mode is replay.ReplayMode.PARTIAL_DIAGNOSTIC
    assert applied == ["partial-one"]


def test_timer_schedule_metadata_recreates_one_shot_and_recurring_events(
    tmp_path: Path,
) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    journal = replay.EventJournal(tmp_path / "events.jsonl", registry)
    applied: list[str] = []
    engine = make_engine(scheduler, journal, applied, "timer-run")
    engine.schedule_timer(
        "timer-recurring",
        TimestampNs(10),
        recurrence_interval_ns=5,
        recurrence_count=1,
    )
    report = engine.run()
    assert report.processed_event_count == 2
    assert len(applied) == 2
    assert scheduler.timers.snapshot().states == ()

    replay_scheduler, _ = make_scheduler(registry)
    replay_applied: list[str] = []
    timer_replay = make_engine(replay_scheduler, journal, replay_applied, "timer-replay")
    replay_report = timer_replay.run()
    assert replay_report.processed_event_count == 2
    assert replay_applied == applied
    assert replay_scheduler.snapshot() == scheduler.snapshot()


def test_checkpoint_restores_pending_timer_state_and_queue(tmp_path: Path) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    journal = replay.EventJournal(tmp_path / "events.jsonl", registry)
    applied: list[str] = []
    engine = make_engine(scheduler, journal, applied, "timer-checkpoint")
    engine.schedule_timer(
        "pending-timer",
        TimestampNs(10),
        recurrence_interval_ns=5,
        recurrence_count=1,
    )
    store = make_store(tmp_path, registry)
    checkpoint = store.create(
        make_snapshot(scheduler),
        run_id=RunId("timer-checkpoint-run"),
        experiment_id=None,
        last_committed_journal_sequence=0,
        last_committed_event_id=None,
        config_sha256=CONFIG_HASH,
        dataset_revision_ids=DATASET_REVISIONS,
        code_revision="abc123",
        component_schema_versions=COMPONENT_VERSIONS,
    )
    plan = replay.RecoveryManager(store, journal).recover(make_compatibility())
    assert plan.checkpoint is not None
    restored_bus = make_bus(registry)
    restored = plan.restore_scheduler(restored_bus)
    resumed_applied: list[str] = []
    resumed = replay.ReplayEngine(
        restored,
        journal,
        lambda result: resumed_applied.append(str(result.event_id)),
        replay_id=RunId("timer-resume"),
        dataset_revision_ids=DATASET_REVISIONS,
        config_sha256=CONFIG_HASH,
        software_version="test",
        code_revision="abc123",
        checkpoint_origin=checkpoint.manifest.checkpoint_id,
    )
    report = resumed.run(mode=replay.ReplayMode.CHECKPOINT, after_journal_sequence=0)
    assert report.processed_event_count == 2
    assert len(resumed_applied) == 2
    assert restored.timers.snapshot().states == ()


def test_invalid_event_schema_is_journaled_as_rejected_not_dispatched(
    tmp_path: Path,
) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    journal = replay.EventJournal(tmp_path / "events.jsonl", registry)
    engine = make_engine(scheduler, journal, [], "reject-run")
    invalid = EventEnvelope(
        event_id=EventId("invalid-schema"),
        event_type=EventType.REPLAY_STARTED,
        source_id=SourceId("replay-tests"),
        ingest_ts_ns=TimestampNs(10),
        schema_version=999,
        payload=SystemPayload("replay"),
        ingest_sequence=0,
        available_at_ns=TimestampNs(10),
        barrier_ts_ns=TimestampNs(10),
        producer_category="system",
    )
    with pytest.raises(EventSchemaError):
        engine.accept(invalid)
    assert [item.status for item in journal.read_records()] == [
        replay.JournalStatus.RECEIVED,
        replay.JournalStatus.REJECTED,
    ]
    assert journal.accepted_events() == ()


def test_journal_detects_external_writer_and_refreshes_cached_tail(tmp_path: Path) -> None:
    registry = build_default_event_registry()
    first = replay.EventJournal(tmp_path / "events.jsonl", registry)
    second = replay.EventJournal(tmp_path / "events.jsonl", registry)
    first.append(make_event("external-one", 10), replay.JournalStatus.ACCEPTED)
    second.append(make_event("external-two", 20, ingest_sequence=1), replay.JournalStatus.ACCEPTED)
    third = first.append(
        make_event("external-three", 30, ingest_sequence=2), replay.JournalStatus.ACCEPTED
    )
    assert third.journal_sequence == 3
    assert first.verify().record_count == 3


def test_recovery_falls_back_from_corrupt_latest_checkpoint(tmp_path: Path) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    journal = replay.EventJournal(tmp_path / "events.jsonl", registry)
    store = make_store(tmp_path, registry)
    first = store.create(
        make_snapshot(scheduler, {"checkpoint": "first"}),
        run_id=RunId("fallback-run"),
        experiment_id=None,
        last_committed_journal_sequence=0,
        last_committed_event_id=None,
        config_sha256=CONFIG_HASH,
        dataset_revision_ids=DATASET_REVISIONS,
        code_revision="abc123",
        component_schema_versions=COMPONENT_VERSIONS,
    )
    second = store.create(
        make_snapshot(scheduler, {"checkpoint": "second"}),
        run_id=RunId("fallback-run"),
        experiment_id=None,
        last_committed_journal_sequence=0,
        last_committed_event_id=None,
        config_sha256=CONFIG_HASH,
        dataset_revision_ids=DATASET_REVISIONS,
        code_revision="abc123",
        component_schema_versions=COMPONENT_VERSIONS,
    )
    older_id, newer_id = sorted((first.manifest.checkpoint_id, second.manifest.checkpoint_id))
    corrupted_manifest = store.root / newer_id / "manifest.json"
    corrupted_manifest.write_bytes(corrupted_manifest.read_bytes() + b" ")
    plan = replay.RecoveryManager(store, journal).recover(make_compatibility())
    assert plan.checkpoint is not None
    assert plan.checkpoint.manifest.checkpoint_id == older_id
    assert plan.rejected_checkpoint_ids == (newer_id,)
    assert "CheckpointError" in plan.rejected_checkpoint_reasons[0][1]


def test_checkpoint_compatibility_rejects_missing_component_schema(tmp_path: Path) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    store = make_store(tmp_path, registry)
    bundle = store.create(
        make_snapshot(scheduler),
        run_id=RunId("schema-run"),
        experiment_id=None,
        last_committed_journal_sequence=0,
        last_committed_event_id=None,
        config_sha256=CONFIG_HASH,
        dataset_revision_ids=DATASET_REVISIONS,
        code_revision="abc123",
        component_schema_versions=COMPONENT_VERSIONS,
    )
    incompatible = replay.ReplayCompatibility(
        config_sha256=CONFIG_HASH,
        dataset_revision_ids=DATASET_REVISIONS,
        supported_component_schema_versions=(("scheduler", 1),),
    )
    with pytest.raises(CheckpointCompatibilityError):
        replay.validate_checkpoint_compatibility(bundle.manifest, incompatible)


def test_timer_is_journaled_before_queue_and_timer_state_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    journal = replay.EventJournal(tmp_path / "events.jsonl", registry)
    engine = make_engine(scheduler, journal, [], "timer-atomic-run")
    original_append = journal.append

    def append_before_timer_state(*args, **kwargs):
        record = original_append(*args, **kwargs)
        assert scheduler.queue.peek() is None
        assert scheduler.timers.snapshot().states == ()
        return record

    monkeypatch.setattr(journal, "append", append_before_timer_state)
    event = engine.schedule_timer("atomic-timer", TimestampNs(10))
    assert scheduler.queue.peek() == event
    assert len(scheduler.timers.snapshot().states) == 1
    assert journal.read_records()[0].status is replay.JournalStatus.ACCEPTED


def test_failed_timer_journal_append_leaves_scheduler_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    journal = replay.EventJournal(tmp_path / "events.jsonl", registry)
    engine = make_engine(scheduler, journal, [], "timer-atomic-failure")

    def fail_append(*args, **kwargs):
        raise RuntimeError("journal unavailable")

    monkeypatch.setattr(journal, "append", fail_append)
    with pytest.raises(RuntimeError):
        engine.schedule_timer("unpersisted-timer", TimestampNs(10))
    assert scheduler.queue.peek() is None
    assert scheduler.timers.snapshot().states == ()
    assert scheduler.snapshot().next_ingest_sequence == 0


def test_journal_allows_recovery_from_interrupted_dispatch_attempts(tmp_path: Path) -> None:
    journal = replay.EventJournal(tmp_path / "events.jsonl", build_default_event_registry())
    event = make_event("interrupted-dispatch", 10)
    journal.append(event, replay.JournalStatus.ACCEPTED)
    journal.append(event, replay.JournalStatus.DISPATCHED, processing_sequence=1)
    journal.append(event, replay.JournalStatus.DISPATCHED, processing_sequence=1)
    journal.append(event, replay.JournalStatus.FAILED, processing_sequence=1)
    journal.append(event, replay.JournalStatus.DISPATCHED, processing_sequence=1)
    journal.append(event, replay.JournalStatus.COMMITTED, processing_sequence=1)
    assert journal.read_records()[-1].status is replay.JournalStatus.COMMITTED


def test_checkpoint_without_commit_marker_is_not_discoverable(tmp_path: Path) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    store = make_store(tmp_path, registry)
    bundle = store.create(
        make_snapshot(scheduler),
        run_id=RunId("marker-run"),
        experiment_id=None,
        last_committed_journal_sequence=0,
        last_committed_event_id=None,
        config_sha256=CONFIG_HASH,
        dataset_revision_ids=DATASET_REVISIONS,
        code_revision="abc123",
        component_schema_versions=COMPONENT_VERSIONS,
    )
    marker = store.root / bundle.manifest.checkpoint_id / "COMMITTED"
    marker.unlink()
    assert store.checkpoint_ids() == ()
    with pytest.raises(CheckpointError):
        store.load(bundle.manifest.checkpoint_id)


def test_state_snapshot_rejects_queue_timer_without_timer_state() -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    scheduler.schedule_timer("snapshot-timer", TimestampNs(10))
    snapshot = make_snapshot(scheduler)
    raw = json.loads(snapshot.to_bytes())
    raw["scheduler"]["timers"]["states"] = []
    invalid = canonical_json_bytes(raw)
    with pytest.raises(ValueError):
        replay.StateSnapshot.from_bytes(invalid, registry)


def test_verification_replay_reports_state_digest_parity(tmp_path: Path) -> None:
    registry = build_default_event_registry()
    journal = replay.EventJournal(tmp_path / "events.jsonl", registry)
    initial_scheduler, _ = make_scheduler(registry)
    initial_applied: list[str] = []
    initial = make_engine(initial_scheduler, journal, initial_applied, "parity-source")
    initial.accept(make_event("parity-event", 10))
    expected = initial.run().final_state_sha256

    verify_scheduler, _ = make_scheduler(registry)
    verified = make_engine(verify_scheduler, journal, [], "parity-check")
    report = verified.run(
        mode=replay.ReplayMode.VERIFICATION,
        expected_state_sha256=expected,
    )
    assert report.parity_passed is True
    assert report.final_state_sha256 == expected


def test_checkpoint_recovery_includes_pending_input_accepted_before_boundary(
    tmp_path: Path,
) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    journal = replay.EventJournal(tmp_path / "events.jsonl", registry)
    pending = make_event("pending-before-boundary", 30, ingest_sequence=2)
    committed = make_event("committed-boundary", 20, ingest_sequence=1)
    journal.append(pending, replay.JournalStatus.ACCEPTED)
    journal.append(committed, replay.JournalStatus.RECEIVED)
    journal.append(committed, replay.JournalStatus.VALIDATED)
    journal.append(committed, replay.JournalStatus.ACCEPTED)
    scheduler.schedule(committed)
    journal.append(committed, replay.JournalStatus.DISPATCHED, processing_sequence=1)
    scheduler.process_next(lambda _: None)
    boundary = journal.append(
        committed, replay.JournalStatus.COMMITTED, processing_sequence=1
    ).journal_sequence

    store = make_store(tmp_path, registry)
    checkpoint = store.create(
        make_snapshot(scheduler),
        run_id=RunId("pending-recovery"),
        experiment_id=None,
        last_committed_journal_sequence=boundary,
        last_committed_event_id=committed.event_id,
        config_sha256=CONFIG_HASH,
        dataset_revision_ids=DATASET_REVISIONS,
        code_revision="abc123",
        component_schema_versions=COMPONENT_VERSIONS,
        journal=journal,
    )
    scheduler.schedule(pending)
    journal.append(pending, replay.JournalStatus.DISPATCHED, processing_sequence=2)
    scheduler.process_next(lambda _: None)
    journal.append(pending, replay.JournalStatus.COMMITTED, processing_sequence=2)
    assert journal.accepted_events(after_journal_sequence=boundary) == (pending,)
    plan = replay.RecoveryManager(store, journal).recover(make_compatibility())
    assert plan.events_to_schedule == (pending,)
    restored = plan.restore_scheduler(make_bus(registry))
    applied: list[str] = []
    resumed = replay.ReplayEngine(
        restored,
        journal,
        lambda result: applied.append(str(result.event_id)),
        replay_id=RunId("pending-recovery-resume"),
        dataset_revision_ids=DATASET_REVISIONS,
        config_sha256=CONFIG_HASH,
        software_version="test",
        code_revision="abc123",
        checkpoint_origin=checkpoint.manifest.checkpoint_id,
    )
    report = resumed.run(
        mode=replay.ReplayMode.CHECKPOINT,
        after_journal_sequence=boundary,
    )
    assert report.processed_event_count == 1
    assert applied == ["pending-before-boundary"]


def make_manifest(**overrides):
    values = {
        "schema_version": 1,
        "checkpoint_id": "checkpoint-test",
        "run_id": RunId("manifest-run"),
        "experiment_id": None,
        "simulation_time_ns": 10,
        "last_committed_journal_sequence": 0,
        "last_committed_event_id": None,
        "snapshot_path": "checkpoints/checkpoint-test/snapshot.json",
        "snapshot_sha256": "a" * 64,
        "snapshot_byte_size": 10,
        "config_sha256": CONFIG_HASH,
        "dataset_revision_ids": DATASET_REVISIONS,
        "code_revision": "abc123",
        "component_schema_versions": COMPONENT_VERSIONS,
        "creation_metadata": (),
    }
    values.update(overrides)
    return replay.CheckpointManifest(**values)


@pytest.mark.parametrize(
    "changes",
    [
        {"schema_version": True},
        {"schema_version": 2},
        {"checkpoint_id": "../escape"},
        {"checkpoint_id": ""},
        {"simulation_time_ns": True},
        {"simulation_time_ns": -1},
        {"last_committed_journal_sequence": True},
        {"last_committed_journal_sequence": -1},
        {"snapshot_byte_size": True},
        {"snapshot_byte_size": 0},
        {"snapshot_sha256": "A" * 64},
        {"config_sha256": "bad"},
        {"snapshot_path": ""},
        {"snapshot_path": "/absolute/snapshot.json"},
        {"snapshot_path": "checkpoints/../snapshot.json"},
        {"code_revision": ""},
        {"dataset_revision_ids": ("",)},
        {"dataset_revision_ids": ("same", "same")},
        {"component_schema_versions": (("scheduler", 1), ("scheduler", 2))},
        {"component_schema_versions": (("", 1),)},
        {"component_schema_versions": (("scheduler", True),)},
        {"component_schema_versions": (("scheduler", 0),)},
        {"creation_metadata": (("", "value"),)},
        {"creation_metadata": (("key", "one"), ("key", "two"))},
    ],
)
def test_checkpoint_manifest_rejects_invalid_contract_fields(changes) -> None:
    with pytest.raises(ValueError):
        make_manifest(**changes)


@pytest.mark.parametrize(
    "changes",
    [
        {"schema_version": True},
        {"schema_version": 2},
        {"dataset_revision_ids": ("",)},
        {"dataset_revision_ids": ("duplicate", "duplicate")},
        {"config_sha256": "A" * 64},
        {"journal_identity": "short"},
        {"numerical_library_versions": (("", "1"),)},
        {"numerical_library_versions": (("numpy", ""),)},
        {"numerical_library_versions": (("numpy", "1"), ("numpy", "2"))},
        {"operator_versions": (("operator", "1"), ("operator", "2"))},
        {"event_ordering_policy": ""},
        {"scheduler_version": ""},
        {"software_version": ""},
        {"code_revision": ""},
        {"random_seed": True},
    ],
)
def test_replay_manifest_rejects_invalid_provenance(changes) -> None:
    values = {
        "schema_version": 1,
        "replay_id": RunId("manifest-replay"),
        "dataset_revision_ids": DATASET_REVISIONS,
        "journal_identity": "b" * 64,
        "event_ordering_policy": "canonical",
        "config_sha256": CONFIG_HASH,
        "software_version": "test",
        "code_revision": "abc123",
        "numerical_library_versions": (("numpy", "2"),),
        "random_seed": 7,
        "scheduler_version": "stage-4.2",
        "operator_versions": (("rolling-mean", "1"),),
    }
    values.update(changes)
    with pytest.raises(ValueError):
        replay.ReplayManifest(**values)


@pytest.mark.parametrize(
    "changes",
    [
        {"config_sha256": "bad"},
        {"dataset_revision_ids": ("",)},
        {"dataset_revision_ids": ("same", "same")},
        {"supported_component_schema_versions": (("scheduler", 1), ("scheduler", 2))},
        {"supported_component_schema_versions": (("", 1),)},
        {"supported_component_schema_versions": (("scheduler", True),)},
        {"supported_component_schema_versions": (("scheduler", 0),)},
        {"require_exact_code_revision": True, "code_revision": None},
    ],
)
def test_replay_compatibility_rejects_invalid_policy(changes) -> None:
    values = {
        "config_sha256": CONFIG_HASH,
        "dataset_revision_ids": DATASET_REVISIONS,
        "supported_component_schema_versions": COMPONENT_VERSIONS,
    }
    values.update(changes)
    with pytest.raises(ValueError):
        replay.ReplayCompatibility(**values)


def test_checkpoint_manifest_round_trip_and_invalid_bytes() -> None:
    manifest = make_manifest(experiment_id=ExperimentId("experiment-one"))
    assert replay.CheckpointManifest.from_bytes(manifest.to_bytes()) == manifest
    for content in (b"{", b"[]", b'{"schema_version":1}'):
        with pytest.raises(ValueError):
            replay.CheckpointManifest.from_bytes(content)


def test_event_codec_round_trips_every_registered_payload_family() -> None:
    registry = build_default_event_registry()
    base = replay.event_to_primitive(make_event("payload-base", 10))
    cases = [
        (
            EventType.BAR_CLOSE,
            "market-data",
            {
                "dataset_id": "dataset",
                "dataset_revision_id": "revision",
                "instrument_id": "BTCUSDT",
                "source_id": "binance",
                "source_record_id": "record",
                "source_revision_id": "source-revision",
                "event_kind": "BAR_CLOSE",
                "valid_from_ns": 10,
                "valid_to_ns": None,
            },
        ),
        (
            EventType.TIMER_FIRED,
            "timer",
            {"timer_id": "timer-one", "scheduled_at_ns": 10, "recurrence_index": 0},
        ),
        (
            EventType.DATA_GAP,
            "data-quality",
            {
                "anomaly_code": "MISSING_BAR",
                "severity": "WARNING",
                "description": "missing observation",
                "source_record_id": None,
            },
        ),
        (
            EventType.FEATURE_UPDATED,
            "domain-reference",
            {"entity_id": "feature-one", "revision_id": "revision-one", "effective_at_ns": 10},
        ),
        (
            EventType.SIMULATED_FILL_RECORDED,
            "oms",
            {
                "order_id": "order-one",
                "fill_id": "fill-one",
                "idempotency_key": "a" * 64,
                "instrument_id": "BTC-USDT",
                "side": "BUY",
                "fill_quantity": "1",
                "fill_price": "100",
                "reference_price": "100",
                "commission": "0.1",
                "commission_currency": "USDT",
                "execution_timestamp_ns": 20,
                "market_data_event_id": "open-event",
                "execution_model_id": "NEXT_OPEN",
                "execution_model_version": "1.0.0",
                "dataset_revision_id": "revision-one",
                "liquidity_flag": "MAKER",
            },
        ),
        (
            EventType.OMS_ORDER_ACKNOWLEDGED,
            "oms",
            {
                "order_id": "order-one",
                "idempotency_key": "ack-key",
                "client_order_id": None,
                "accepted_quantity": "1",
                "requested_leaves_quantity": None,
                "replacement_sequence": None,
                "rejection_code": None,
                "reason": None,
            },
        ),
        (
            EventType.OMS_BUY_BATCH_READY,
            "oms",
            {
                "batch_id": "batch-one",
                "idempotency_key": "batch-key",
                "execution_timestamp_ns": 20,
            },
        ),
    ]
    for event_type, producer, payload in cases:
        primitive = dict(base)
        primitive["event_id"] = f"payload-{event_type.value.lower()}"
        primitive["event_type"] = event_type.value
        primitive["producer_category"] = producer
        primitive["payload"] = payload
        restored = replay.event_from_primitive(primitive, registry)
        assert replay.event_to_primitive(restored)["payload"] == payload


def test_event_codec_can_preserve_unvalidated_receipt_and_rejects_bad_primitives() -> None:
    registry = build_default_event_registry()
    primitive = replay.event_to_primitive(make_event("unvalidated-codec", 10))
    primitive["schema_version"] = 999
    restored = replay.event_from_primitive(primitive, registry, validate=False)
    assert restored.schema_version == 999
    with pytest.raises(ValueError):
        replay.event_from_primitive({**primitive, "payload": []}, registry)
    with pytest.raises(ValueError):
        replay.event_from_primitive({**primitive, "event_type": "NOT_REGISTERED"}, registry)


@pytest.mark.parametrize(
    "changes",
    [
        {"schema_version": True},
        {"schema_version": 2},
        {"journal_sequence": True},
        {"journal_sequence": 0},
        {"processing_sequence": True},
        {"processing_sequence": -1},
        {"content_digest": "bad"},
        {"record_hash": "bad"},
        {"previous_record_hash": "bad"},
        {"source_provenance": (("", "value"),)},
        {"transition_metadata": (("", "value"),)},
    ],
)
def test_journal_record_rejects_invalid_fields(changes) -> None:
    event = make_event("record-validation", 10)
    values = {
        "schema_version": 1,
        "journal_sequence": 1,
        "status": replay.JournalStatus.ACCEPTED,
        "event": event,
        "ordering_key": None,
        "processing_sequence": None,
        "source_provenance": (),
        "transition_metadata": (),
        "content_digest": "a" * 64,
        "previous_record_hash": None,
        "record_hash": "b" * 64,
    }
    values.update(changes)
    with pytest.raises(ValueError):
        replay.JournalRecord(**values)


def test_journal_record_rejects_bad_ordering_key_shape(tmp_path: Path) -> None:
    event = make_event("record-key", 10)
    record = replay.EventJournal(
        tmp_path / "record-key.jsonl", build_default_event_registry()
    ).append(event, replay.JournalStatus.ACCEPTED)
    value = json.loads(record.to_bytes())
    value["ordering_key"] = [1, 2]
    with pytest.raises(ValueError):
        replay.JournalRecord.from_dict(value, build_default_event_registry())


def test_journal_rejects_invalid_status_and_incomplete_ordering_key(tmp_path: Path) -> None:
    journal = replay.EventJournal(tmp_path / "invalid-status.jsonl", build_default_event_registry())
    with pytest.raises(TypeError):
        journal.append(make_event("wrong-status", 10), "ACCEPTED")
    event = EventEnvelope(
        event_id=EventId("no-ordering-key"),
        event_type=EventType.REPLAY_STARTED,
        source_id=SourceId("replay-tests"),
        ingest_ts_ns=TimestampNs(10),
        schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
        payload=SystemPayload("replay"),
        available_at_ns=TimestampNs(10),
        barrier_ts_ns=TimestampNs(10),
        producer_category="system",
    )
    journal.append(event, replay.JournalStatus.RECEIVED)
    with pytest.raises(JournalError):
        journal.append(event, replay.JournalStatus.ACCEPTED)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda value: value.update(journal_sequence=2),
        lambda value: value.update(previous_record_hash="f" * 64),
        lambda value: value.update(content_digest="f" * 64),
        lambda value: value.update(record_hash="f" * 64),
        lambda value: value.update(ordering_key=[1, 2, 3]),
    ],
)
def test_journal_detects_each_record_integrity_failure(tmp_path: Path, mutate) -> None:
    journal = replay.EventJournal(
        tmp_path / "integrity-cases.jsonl", build_default_event_registry()
    )
    record = journal.append(make_event("integrity-cases", 10), replay.JournalStatus.ACCEPTED)
    value = json.loads(record.to_bytes())
    mutate(value)
    journal.path.write_bytes(canonical_json_bytes(value) + b"\n")
    with pytest.raises(JournalIntegrityError):
        journal.verify()


def test_journal_rejects_non_object_json_and_invalid_json(tmp_path: Path) -> None:
    journal = replay.EventJournal(tmp_path / "bad-json.jsonl", build_default_event_registry())
    for raw in (b"[]\n", b"{bad-json}\n"):
        journal.path.write_bytes(raw)
        with pytest.raises(JournalIntegrityError):
            journal.verify()


def test_journal_repair_is_noop_for_missing_or_complete_file(tmp_path: Path) -> None:
    journal = replay.EventJournal(tmp_path / "no-file.jsonl", build_default_event_registry())
    assert journal.repair_trailing_partial_record() == 0
    journal.path.parent.mkdir(parents=True, exist_ok=True)
    journal.path.write_bytes(b"")
    assert journal.repair_trailing_partial_record() == 0
    journal.path.write_bytes(b"complete\n")
    assert journal.repair_trailing_partial_record() == 0


@pytest.mark.parametrize("boundary", [-1, True])
def test_journal_rejects_invalid_accepted_record_boundary(tmp_path: Path, boundary) -> None:
    journal = replay.EventJournal(tmp_path / "boundary.jsonl", build_default_event_registry())
    with pytest.raises(ValueError):
        journal.accepted_records(after_journal_sequence=boundary)
    with pytest.raises(ValueError):
        journal.accepted_events(after_journal_sequence=boundary)


def test_accepted_records_include_pending_and_exclude_rejected_events(tmp_path: Path) -> None:
    journal = replay.EventJournal(
        tmp_path / "accepted-records.jsonl", build_default_event_registry()
    )
    pending = make_event("pending-record", 10)
    rejected = make_event("rejected-record", 20, ingest_sequence=1)
    committed = make_event("committed-record", 30, ingest_sequence=2)
    journal.append(pending, replay.JournalStatus.ACCEPTED)
    journal.append(rejected, replay.JournalStatus.RECEIVED)
    journal.append(rejected, replay.JournalStatus.REJECTED)
    journal.append(committed, replay.JournalStatus.ACCEPTED)
    journal.append(committed, replay.JournalStatus.DISPATCHED, processing_sequence=1)
    journal.append(committed, replay.JournalStatus.COMMITTED, processing_sequence=1)
    assert journal.accepted_events() == (pending, committed)
    assert journal.accepted_events(after_journal_sequence=6) == (pending,)


def test_checkpoint_store_rejects_invalid_creation_boundaries(tmp_path: Path) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    store = make_store(tmp_path, registry)
    with pytest.raises(CheckpointError):
        store.create(
            make_snapshot(scheduler),
            run_id=RunId("bad-clock"),
            experiment_id=None,
            last_committed_journal_sequence=0,
            last_committed_event_id=EventId("not-in-clock"),
            config_sha256=CONFIG_HASH,
            dataset_revision_ids=DATASET_REVISIONS,
            code_revision="abc123",
            component_schema_versions=COMPONENT_VERSIONS,
        )
    with pytest.raises(CheckpointError):
        store.create(
            make_snapshot(scheduler),
            run_id=RunId("missing-journal"),
            experiment_id=None,
            last_committed_journal_sequence=1,
            last_committed_event_id=None,
            config_sha256=CONFIG_HASH,
            dataset_revision_ids=DATASET_REVISIONS,
            code_revision="abc123",
            component_schema_versions=COMPONENT_VERSIONS,
        )


def test_checkpoint_store_rejects_boundary_beyond_tail_and_noncommitted_record(
    tmp_path: Path,
) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    journal = replay.EventJournal(tmp_path / "boundary-events.jsonl", registry)
    store = make_store(tmp_path, registry)
    with pytest.raises(CheckpointError):
        store.create(
            make_snapshot(scheduler),
            run_id=RunId("beyond-tail"),
            experiment_id=None,
            last_committed_journal_sequence=1,
            last_committed_event_id=EventId("missing"),
            config_sha256=CONFIG_HASH,
            dataset_revision_ids=DATASET_REVISIONS,
            code_revision="abc123",
            component_schema_versions=COMPONENT_VERSIONS,
            journal=journal,
        )
    event = make_event("accepted-not-committed", 10)
    journal.append(event, replay.JournalStatus.ACCEPTED)
    with pytest.raises(CheckpointError):
        store.create(
            make_snapshot(scheduler),
            run_id=RunId("not-committed"),
            experiment_id=None,
            last_committed_journal_sequence=1,
            last_committed_event_id=event.event_id,
            config_sha256=CONFIG_HASH,
            dataset_revision_ids=DATASET_REVISIONS,
            code_revision="abc123",
            component_schema_versions=COMPONENT_VERSIONS,
            journal=journal,
        )


def test_checkpoint_store_detects_marker_and_manifest_tampering(tmp_path: Path) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    store = make_store(tmp_path, registry)
    bundle = store.create(
        make_snapshot(scheduler),
        run_id=RunId("tamper-run"),
        experiment_id=None,
        last_committed_journal_sequence=0,
        last_committed_event_id=None,
        config_sha256=CONFIG_HASH,
        dataset_revision_ids=DATASET_REVISIONS,
        code_revision="abc123",
        component_schema_versions=COMPONENT_VERSIONS,
    )
    directory = store.root / bundle.manifest.checkpoint_id
    marker = directory / "COMMITTED"
    marker.write_text("0" * 64, encoding="ascii")
    with pytest.raises(CheckpointError):
        store.load(bundle.manifest.checkpoint_id)
    marker.write_text(bundle.manifest_sha256 + "\n", encoding="ascii")
    manifest_path = directory / "manifest.json"
    value = json.loads(manifest_path.read_bytes())
    value["snapshot_path"] = "checkpoints/elsewhere/snapshot.json"
    manifest_bytes = canonical_json_bytes(value)
    manifest_path.write_bytes(manifest_bytes)
    marker.write_text(hashlib.sha256(manifest_bytes).hexdigest() + "\n", encoding="ascii")
    with pytest.raises(CheckpointError):
        store.load(bundle.manifest.checkpoint_id)
    with pytest.raises(CheckpointError):
        store.load("../escape")


def test_checkpoint_store_detects_snapshot_checksum_and_manifest_identity_mismatch(
    tmp_path: Path,
) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    store = make_store(tmp_path, registry)
    bundle = store.create(
        make_snapshot(scheduler),
        run_id=RunId("snapshot-tamper"),
        experiment_id=None,
        last_committed_journal_sequence=0,
        last_committed_event_id=None,
        config_sha256=CONFIG_HASH,
        dataset_revision_ids=DATASET_REVISIONS,
        code_revision="abc123",
        component_schema_versions=COMPONENT_VERSIONS,
    )
    directory = store.root / bundle.manifest.checkpoint_id
    snapshot_path = directory / "snapshot.json"
    original = snapshot_path.read_bytes()
    snapshot_path.write_bytes(original[:-1] + (b" " if original[-1:] != b" " else b"!"))
    with pytest.raises(CheckpointError):
        store.load(bundle.manifest.checkpoint_id)
    snapshot_path.write_bytes(original)
    manifest_path = directory / "manifest.json"
    value = json.loads(manifest_path.read_bytes())
    value["checkpoint_id"] = "different-id"
    manifest_bytes = canonical_json_bytes(value)
    manifest_path.write_bytes(manifest_bytes)
    (directory / "COMMITTED").write_text(
        hashlib.sha256(manifest_bytes).hexdigest() + "\n", encoding="ascii"
    )
    with pytest.raises(CheckpointError):
        store.load(bundle.manifest.checkpoint_id)


def test_state_snapshot_rejects_invalid_shapes_and_schema() -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    snapshot = make_snapshot(scheduler)
    with pytest.raises(ValueError):
        replay.StateSnapshot.from_bytes(b"{", registry)
    for mutation in (
        lambda value: value.update(schema_version=2),
        lambda value: value.update(application_state=[]),
        lambda value: value.update(operator_states=[]),
        lambda value: value.update(scheduler={}),
    ):
        raw = json.loads(snapshot.to_bytes())
        mutation(raw)
        with pytest.raises(ValueError):
            replay.StateSnapshot.from_bytes(canonical_json_bytes(raw), registry)
    with pytest.raises(ValueError):
        replay.StateSnapshot(1, scheduler.snapshot(), {"": 1}, {})
    with pytest.raises(ValueError):
        replay.StateSnapshot(1, scheduler.snapshot(), {}, {"": 1})


def test_state_snapshot_rejects_duplicate_and_inconsistent_timer_history() -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    scheduler.schedule_timer("snapshot-duplicate", TimestampNs(10))
    snapshot = make_snapshot(scheduler)
    raw = json.loads(snapshot.to_bytes())
    raw["scheduler"]["timers"]["used_timer_ids"].append("snapshot-duplicate")
    with pytest.raises(ValueError):
        replay.StateSnapshot.from_bytes(canonical_json_bytes(raw), registry)
    raw = json.loads(snapshot.to_bytes())
    raw["scheduler"]["timers"]["states"][0]["source_priority"] = 99
    with pytest.raises(ValueError):
        replay.StateSnapshot.from_bytes(canonical_json_bytes(raw), registry)


def test_recovery_fails_closed_without_checkpoint_when_full_replay_disabled(
    tmp_path: Path,
) -> None:
    registry = build_default_event_registry()
    journal = replay.EventJournal(tmp_path / "empty-recovery.jsonl", registry)
    store = make_store(tmp_path, registry)
    with pytest.raises(RecoveryError):
        replay.RecoveryManager(store, journal).recover(
            make_compatibility(), allow_full_replay=False
        )
    plan = replay.RecoveryManager(store, journal).recover(make_compatibility())
    assert plan.used_full_replay
    with pytest.raises(RecoveryError):
        plan.restore_scheduler(make_bus(registry))


@pytest.mark.parametrize(
    "kwargs",
    [
        {"mode": replay.ReplayMode.FULL, "after_journal_sequence": 1},
        {"mode": replay.ReplayMode.CHECKPOINT, "after_journal_sequence": 0},
        {"mode": replay.ReplayMode.PARTIAL_DIAGNOSTIC},
        {"mode": replay.ReplayMode.FULL, "max_events": 1},
        {"mode": replay.ReplayMode.FULL, "through_timestamp_ns": TimestampNs(10)},
        {"mode": replay.ReplayMode.VERIFICATION},
        {"mode": replay.ReplayMode.FULL, "max_events": True},
        {"mode": replay.ReplayMode.FULL, "max_events": 0},
    ],
)
def test_replay_engine_rejects_invalid_run_modes_and_bounds(tmp_path: Path, kwargs) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    engine = make_engine(
        scheduler,
        replay.EventJournal(tmp_path / "invalid-run.jsonl", registry),
        [],
        "invalid-run",
    )
    with pytest.raises(ValueError):
        engine.run(**kwargs)


def test_replay_engine_accepts_assigned_ingest_sequence_and_rejects_schedule_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    journal = replay.EventJournal(tmp_path / "accept-failure.jsonl", registry)
    engine = make_engine(scheduler, journal, [], "accept-failure")
    event = EventEnvelope(
        event_id=EventId("assigned-sequence"),
        event_type=EventType.REPLAY_STARTED,
        source_id=SourceId("replay-tests"),
        ingest_ts_ns=TimestampNs(10),
        schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
        payload=SystemPayload("replay"),
        available_at_ns=TimestampNs(10),
        barrier_ts_ns=TimestampNs(10),
        producer_category="system",
    )
    assigned = engine.accept(event)
    assert assigned.ingest_sequence == 0

    def fail_schedule(_event):
        raise RuntimeError("queue rejected event")

    monkeypatch.setattr(scheduler, "schedule", fail_schedule)
    with pytest.raises(RuntimeError):
        engine.accept(make_event("schedule-failed", 20, ingest_sequence=1))
    assert journal.read_records()[-1].status is replay.JournalStatus.FAILED


def test_replay_engine_supports_timestamp_bounded_and_failed_verification_reports(
    tmp_path: Path,
) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    journal = replay.EventJournal(tmp_path / "bounded-replay.jsonl", registry)
    engine = make_engine(scheduler, journal, [], "bounded-replay")
    engine.accept(make_event("bounded-one", 10))
    engine.accept(make_event("bounded-two", 20, ingest_sequence=1))
    partial = engine.run(
        mode=replay.ReplayMode.PARTIAL_DIAGNOSTIC,
        through_timestamp_ns=TimestampNs(10),
    )
    assert partial.processed_event_count == 1
    assert partial.complete is False
    verify_scheduler, _ = make_scheduler(registry)
    verify_engine = make_engine(verify_scheduler, journal, [], "verify-fail")
    report = verify_engine.run(
        mode=replay.ReplayMode.VERIFICATION,
        expected_state_sha256="0" * 64,
    )
    assert report.parity_passed is False


def test_replay_engine_rejects_stale_snapshot_provider(tmp_path: Path) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    journal = replay.EventJournal(tmp_path / "stale-snapshot.jsonl", registry)
    engine = make_engine(
        scheduler,
        journal,
        [],
        "stale-snapshot",
        snapshot_provider=lambda: make_snapshot(
            EventScheduler(make_bus(registry), EventQueue(registry))
        ),
    )
    engine.accept(make_event("stale-snapshot-event", 10))
    with pytest.raises(ReplayEngineError):
        engine.run()


def test_replay_engine_does_not_reschedule_events_already_in_queue(tmp_path: Path) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    journal = replay.EventJournal(tmp_path / "prequeued.jsonl", registry)
    event = make_event("prequeued-event", 10)
    journal.append(event, replay.JournalStatus.ACCEPTED)
    scheduler.schedule(event)
    engine = make_engine(scheduler, journal, [], "prequeued")
    report = engine.run()
    assert report.processed_event_ids == ("prequeued-event",)


def test_replay_engine_recreates_timer_and_rejects_identity_mismatch(tmp_path: Path) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    journal = replay.EventJournal(tmp_path / "timer-mismatch.jsonl", registry)
    event = EventEnvelope(
        event_id=EventId("not-a-timer"),
        event_type=EventType.TIMER_FIRED,
        source_id=SourceId("replay-tests"),
        ingest_ts_ns=TimestampNs(10),
        schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
        payload=TimerPayload("different-timer", TimestampNs(10)),
        ingest_sequence=0,
        available_at_ns=TimestampNs(10),
        barrier_ts_ns=TimestampNs(10),
        producer_category="timer",
    )
    journal.append(
        event,
        replay.JournalStatus.ACCEPTED,
        transition_metadata=(
            ("timer_id", "different-timer"),
            ("scheduled_at_ns", "10"),
            ("source_priority", "0"),
            ("recurrence_interval_ns", ""),
            ("recurrence_count", "0"),
        ),
    )
    engine = make_engine(scheduler, journal, [], "timer-mismatch")
    with pytest.raises(ReplayEngineError):
        engine.run()


def test_replay_engine_replays_queue_duplicate_as_idempotent(tmp_path: Path) -> None:
    registry = build_default_event_registry()
    scheduler, bus = make_scheduler(registry)
    journal = replay.EventJournal(tmp_path / "duplicate-replay.jsonl", registry)
    event = make_event("duplicate-replay", 10)
    journal.append(event, replay.JournalStatus.ACCEPTED)
    bus.dispatch(event)
    scheduler.schedule(event)
    engine = make_engine(scheduler, journal, [], "duplicate-replay")
    report = engine.run()
    assert report.processed_event_count == 1
    assert report.duplicate_event_count == 1


def test_integrity_helpers_reject_wrong_input_and_malformed_digest() -> None:
    with pytest.raises(TypeError):
        sha256_bytes("not-bytes")
    assert verify_sha256(b"content", "short") is False
    assert verify_sha256(b"content", "G" * 64) is False


def test_compatibility_rejects_dataset_and_exact_code_revision_mismatch() -> None:
    manifest = make_manifest()
    with pytest.raises(CheckpointCompatibilityError):
        replay.validate_checkpoint_compatibility(
            manifest,
            replay.ReplayCompatibility(
                config_sha256=CONFIG_HASH,
                dataset_revision_ids=("different-dataset",),
                supported_component_schema_versions=COMPONENT_VERSIONS,
            ),
        )
    with pytest.raises(CheckpointCompatibilityError):
        replay.validate_checkpoint_compatibility(
            manifest,
            replay.ReplayCompatibility(
                config_sha256=CONFIG_HASH,
                dataset_revision_ids=DATASET_REVISIONS,
                supported_component_schema_versions=COMPONENT_VERSIONS,
                code_revision="different-code",
                require_exact_code_revision=True,
            ),
        )


def test_checkpoint_store_rejects_zero_boundary_with_committed_event(
    tmp_path: Path,
) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    event = make_event("checkpoint-clock-event", 10)
    scheduler.schedule(event)
    scheduler.process_next(lambda _: None)
    store = make_store(tmp_path, registry)
    with pytest.raises(CheckpointError):
        store.create(
            make_snapshot(scheduler),
            run_id=RunId("invalid-initial-boundary"),
            experiment_id=None,
            last_committed_journal_sequence=0,
            last_committed_event_id=event.event_id,
            config_sha256=CONFIG_HASH,
            dataset_revision_ids=DATASET_REVISIONS,
            code_revision="abc123",
            component_schema_versions=COMPONENT_VERSIONS,
        )


def test_checkpoint_store_wraps_snapshot_decode_and_publication_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    store = make_store(tmp_path, registry)
    snapshot = make_snapshot(scheduler)

    def reject_decode(cls, content, event_registry):
        raise ValueError("unsupported state")

    monkeypatch.setattr(replay.StateSnapshot, "from_bytes", classmethod(reject_decode))
    with pytest.raises(CheckpointError, match="typed decoder"):
        store.create(
            snapshot,
            run_id=RunId("decode-failure"),
            experiment_id=None,
            last_committed_journal_sequence=0,
            last_committed_event_id=None,
            config_sha256=CONFIG_HASH,
            dataset_revision_ids=DATASET_REVISIONS,
            code_revision="abc123",
            component_schema_versions=COMPONENT_VERSIONS,
        )
    monkeypatch.undo()

    def fail_write(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(store.writer, "write_bytes", fail_write)
    with pytest.raises(CheckpointError, match="publication failed"):
        store.create(
            snapshot,
            run_id=RunId("write-failure"),
            experiment_id=None,
            last_committed_journal_sequence=0,
            last_committed_event_id=None,
            config_sha256=CONFIG_HASH,
            dataset_revision_ids=DATASET_REVISIONS,
            code_revision="abc123",
            component_schema_versions=COMPONENT_VERSIONS,
        )


@pytest.mark.parametrize(
    "field,value",
    [("simulation_time_ns", 999), ("last_committed_event_id", "wrong-event")],
)
def test_checkpoint_load_rejects_manifest_snapshot_state_mismatch(
    tmp_path: Path, field: str, value
) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    store = make_store(tmp_path, registry)
    bundle = store.create(
        make_snapshot(scheduler),
        run_id=RunId("manifest-snapshot-mismatch"),
        experiment_id=None,
        last_committed_journal_sequence=0,
        last_committed_event_id=None,
        config_sha256=CONFIG_HASH,
        dataset_revision_ids=DATASET_REVISIONS,
        code_revision="abc123",
        component_schema_versions=COMPONENT_VERSIONS,
    )
    directory = store.root / bundle.manifest.checkpoint_id
    manifest_path = directory / "manifest.json"
    raw = json.loads(manifest_path.read_bytes())
    raw[field] = value
    if field == "last_committed_event_id":
        raw[field] = str(value)
    encoded = canonical_json_bytes(raw)
    manifest_path.write_bytes(encoded)
    (directory / "COMMITTED").write_text(
        hashlib.sha256(encoded).hexdigest() + "\n", encoding="ascii"
    )
    with pytest.raises(CheckpointError):
        store.load(bundle.manifest.checkpoint_id)


def test_journal_append_wraps_os_write_failures_and_read_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal = replay.EventJournal(tmp_path / "write-failure.jsonl", build_default_event_registry())
    monkeypatch.setattr("momentum_research_lab.engine.replay.journal.os.write", lambda *_: 0)
    with pytest.raises(JournalError):
        journal.append(make_event("zero-write", 10), replay.JournalStatus.ACCEPTED)
    monkeypatch.undo()

    journal.path.write_bytes(b"")
    assert journal.verify().record_count == 0

    def fail_read(_path):
        raise OSError("read failed")

    monkeypatch.setattr(Path, "read_bytes", fail_read)
    with pytest.raises(JournalError):
        journal.read_records()


def test_journal_detects_ordering_key_and_missing_key_integrity_failures(
    tmp_path: Path,
) -> None:
    registry = build_default_event_registry()
    journal = replay.EventJournal(tmp_path / "ordering-integrity.jsonl", registry)
    event = make_event("ordering-integrity", 10)
    record = journal.append(event, replay.JournalStatus.ACCEPTED)
    wrong_key = dataclasses.replace(
        record.ordering_key,
        barrier_ts_ns=record.ordering_key.barrier_ts_ns + 1,
    )
    candidate = dataclasses.replace(record, ordering_key=wrong_key, record_hash="0" * 64)
    candidate = dataclasses.replace(
        candidate,
        record_hash=hashlib.sha256(canonical_json_bytes(candidate.hash_payload())).hexdigest(),
    )
    journal.path.write_bytes(candidate.to_bytes() + b"\n")
    with pytest.raises(JournalIntegrityError):
        journal.verify()

    no_key = EventEnvelope(
        event_id=EventId("accepted-without-key"),
        event_type=EventType.REPLAY_STARTED,
        source_id=SourceId("replay-tests"),
        ingest_ts_ns=TimestampNs(10),
        schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
        payload=SystemPayload("replay"),
        available_at_ns=TimestampNs(10),
        barrier_ts_ns=TimestampNs(10),
        producer_category="system",
    )
    second = replay.EventJournal(tmp_path / "missing-key.jsonl", registry)
    received = second.append(no_key, replay.JournalStatus.RECEIVED)
    accepted = dataclasses.replace(
        received, status=replay.JournalStatus.ACCEPTED, record_hash="0" * 64
    )
    accepted = dataclasses.replace(
        accepted,
        record_hash=hashlib.sha256(canonical_json_bytes(accepted.hash_payload())).hexdigest(),
    )
    second.path.write_bytes(accepted.to_bytes() + b"\n")
    with pytest.raises(JournalIntegrityError):
        second.verify()


def test_accepted_records_skip_events_rejected_after_acceptance(tmp_path: Path) -> None:
    journal = replay.EventJournal(
        tmp_path / "accepted-then-rejected.jsonl", build_default_event_registry()
    )
    event = make_event("accepted-then-rejected", 10)
    journal.append(event, replay.JournalStatus.ACCEPTED)
    journal.append(event, replay.JournalStatus.REJECTED)
    assert journal.accepted_records() == ()


def test_state_snapshot_rejects_boolean_version_and_non_scheduler_state() -> None:
    scheduler, _ = make_scheduler(build_default_event_registry())
    with pytest.raises(ValueError):
        replay.StateSnapshot(True, scheduler.snapshot(), {}, {})
    with pytest.raises(TypeError):
        replay.StateSnapshot(1, {}, {}, {})


def test_state_snapshot_rejects_all_timer_identity_inconsistencies() -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    scheduler.schedule_timer("timer-a", TimestampNs(10))
    scheduler.schedule_timer("timer-b", TimestampNs(20))
    snapshot = make_snapshot(scheduler)

    duplicate_active = json.loads(snapshot.to_bytes())
    duplicate_active["scheduler"]["timers"]["states"][1]["timer_id"] = "timer-a"
    duplicate_active["scheduler"]["queue"]["events"][1]["payload"]["timer_id"] = "timer-a"
    with pytest.raises(ValueError):
        replay.StateSnapshot.from_bytes(canonical_json_bytes(duplicate_active), registry)

    duplicate_history = json.loads(snapshot.to_bytes())
    duplicate_history["scheduler"]["timers"]["used_timer_ids"].append("timer-a")
    with pytest.raises(ValueError):
        replay.StateSnapshot.from_bytes(canonical_json_bytes(duplicate_history), registry)

    missing_history = json.loads(snapshot.to_bytes())
    missing_history["scheduler"]["timers"]["used_timer_ids"] = []
    with pytest.raises(ValueError):
        replay.StateSnapshot.from_bytes(canonical_json_bytes(missing_history), registry)


def test_recovery_rejects_checkpoint_beyond_verified_journal_tail(tmp_path: Path) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    journal = replay.EventJournal(tmp_path / "recovery-tail.jsonl", registry)
    store = make_store(tmp_path, registry)
    bundle = store.create(
        make_snapshot(scheduler),
        run_id=RunId("recovery-tail"),
        experiment_id=None,
        last_committed_journal_sequence=0,
        last_committed_event_id=None,
        config_sha256=CONFIG_HASH,
        dataset_revision_ids=DATASET_REVISIONS,
        code_revision="abc123",
        component_schema_versions=COMPONENT_VERSIONS,
    )
    directory = store.root / bundle.manifest.checkpoint_id
    manifest_path = directory / "manifest.json"
    raw = json.loads(manifest_path.read_bytes())
    raw["last_committed_journal_sequence"] = 1
    encoded = canonical_json_bytes(raw)
    manifest_path.write_bytes(encoded)
    (directory / "COMMITTED").write_text(
        hashlib.sha256(encoded).hexdigest() + "\n", encoding="ascii"
    )
    plan = replay.RecoveryManager(store, journal).recover(make_compatibility())
    assert plan.used_full_replay
    assert "beyond verified journal tail" in plan.rejected_checkpoint_reasons[0][1]


def test_recovery_rejects_checkpoint_whose_journal_boundary_is_not_committed(
    tmp_path: Path,
) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    journal_path = tmp_path / "recovery-boundary.jsonl"
    journal = replay.EventJournal(journal_path, registry)
    event = make_event("recovery-boundary", 10)
    journal.append(event, replay.JournalStatus.ACCEPTED)
    journal.append(event, replay.JournalStatus.DISPATCHED, processing_sequence=1)
    scheduler.schedule(event)
    scheduler.process_next(lambda _: None)
    journal.append(event, replay.JournalStatus.COMMITTED, processing_sequence=1)
    store = make_store(tmp_path, registry)
    store.create(
        make_snapshot(scheduler),
        run_id=RunId("recovery-boundary"),
        experiment_id=None,
        last_committed_journal_sequence=3,
        last_committed_event_id=event.event_id,
        config_sha256=CONFIG_HASH,
        dataset_revision_ids=DATASET_REVISIONS,
        code_revision="abc123",
        component_schema_versions=COMPONENT_VERSIONS,
        journal=journal,
    )
    replacement = replay.EventJournal(tmp_path / "replacement.jsonl", registry)
    replacement.append(event, replay.JournalStatus.ACCEPTED)
    replacement.append(event, replay.JournalStatus.DISPATCHED, processing_sequence=1)
    replacement.append(event, replay.JournalStatus.FAILED, processing_sequence=1)
    journal.path.write_bytes(replacement.path.read_bytes())
    plan = replay.RecoveryManager(store, journal).recover(make_compatibility())
    assert plan.used_full_replay
    assert "committed journal boundary" in plan.rejected_checkpoint_reasons[0][1]


def test_replay_manifest_serializes_and_empty_replay_is_complete(tmp_path: Path) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    engine = make_engine(
        scheduler,
        replay.EventJournal(tmp_path / "empty-replay.jsonl", registry),
        [],
        "empty-replay",
    )
    report = engine.run()
    assert report.complete
    assert report.processed_event_count == 0
    assert report.manifest.to_bytes()


def test_replay_internal_helpers_cover_duplicate_and_empty_queue_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = build_default_event_registry()
    scheduler, _ = make_scheduler(registry)
    journal = replay.EventJournal(tmp_path / "internal-paths.jsonl", registry)
    event = make_event("internal-duplicate", 10)
    record = journal.append(event, replay.JournalStatus.ACCEPTED)
    scheduler.schedule(event)
    engine = make_engine(scheduler, journal, [], "internal-paths")
    engine._schedule_record(record)
    assert journal.read_records()[-1].status is replay.JournalStatus.COMMITTED

    empty_scheduler, _ = make_scheduler(registry)
    empty_engine = make_engine(
        empty_scheduler,
        replay.EventJournal(tmp_path / "empty-internal.jsonl", registry),
        [],
        "empty-internal",
    )
    assert empty_engine._process_one() is None

    queued_scheduler, _ = make_scheduler(registry)
    queued_journal = replay.EventJournal(tmp_path / "process-raises.jsonl", registry)
    queued_event = make_event("process-raises", 20)
    queued_journal.append(queued_event, replay.JournalStatus.ACCEPTED)
    queued_scheduler.schedule(queued_event)
    queued_engine = make_engine(queued_scheduler, queued_journal, [], "process-raises")

    def fail_process(_commit):
        raise RuntimeError("scheduler failed before state commit")

    monkeypatch.setattr(queued_scheduler, "process_next", fail_process)
    with pytest.raises(RuntimeError):
        queued_engine._process_one()
    assert queued_journal.read_records()[-1].status is replay.JournalStatus.FAILED

    none_scheduler, _ = make_scheduler(registry)
    none_journal = replay.EventJournal(tmp_path / "process-none.jsonl", registry)
    none_event = make_event("process-none", 30)
    none_journal.append(none_event, replay.JournalStatus.ACCEPTED)
    none_scheduler.schedule(none_event)
    none_engine = make_engine(none_scheduler, none_journal, [], "process-none")
    monkeypatch.setattr(none_scheduler, "process_next", lambda _commit: None)
    assert none_engine._process_one() is None
