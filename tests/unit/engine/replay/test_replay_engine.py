"""Journal, replay, checkpoint and restart-recovery contract tests."""

from __future__ import annotations

import hashlib
import json
from importlib import import_module
from pathlib import Path

import pytest

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.events import EVENT_ENVELOPE_SCHEMA_VERSION, EventEnvelope
from momentum_research_lab.domain.identifiers import EventId, RunId, SourceId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine.errors import (
    CheckpointCompatibilityError,
    CheckpointError,
    EventSchemaError,
    JournalError,
    JournalIntegrityError,
    RecoveryError,
)
from momentum_research_lab.engine.events.dispatcher import EventBus
from momentum_research_lab.engine.events.handlers import HandlerRegistration
from momentum_research_lab.engine.events.payloads import SystemPayload
from momentum_research_lab.engine.events.registry import build_default_event_registry
from momentum_research_lab.engine.events.results import HandlerResult
from momentum_research_lab.engine.scheduler import EventQueue, EventScheduler
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


replay = import_module("momentum_research_lab.engine.replay")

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
        snapshot_provider=lambda: make_snapshot(
            full_scheduler, {"applied": applied_full.copy()}
        ),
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
    older_id, newer_id = sorted(
        (first.manifest.checkpoint_id, second.manifest.checkpoint_id)
    )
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
    journal = replay.EventJournal(
        tmp_path / "events.jsonl", build_default_event_registry()
    )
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
