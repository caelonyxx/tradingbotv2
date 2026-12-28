"""Future-event isolation and operator-state replay/checkpoint parity."""

from __future__ import annotations

import hashlib
from pathlib import Path

from momentum_research_lab.computation import (
    ExponentialMovingAverage,
    OperatorSnapshot,
    RollingMean,
    RollingVariance,
)
from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.events import EVENT_ENVELOPE_SCHEMA_VERSION, EventEnvelope
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    EventId,
    InstrumentId,
    RunId,
    SourceId,
)
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine.events.dispatcher import EventBus
from momentum_research_lab.engine.events.handlers import HandlerRegistration
from momentum_research_lab.engine.events.payloads import MarketDataReferencePayload
from momentum_research_lab.engine.events.registry import EventRegistry, build_default_event_registry
from momentum_research_lab.engine.events.results import HandlerResult
from momentum_research_lab.engine.replay import (
    CheckpointStore,
    EventJournal,
    RecoveryManager,
    ReplayCompatibility,
    ReplayEngine,
    ReplayMode,
    StateSnapshot,
)
from momentum_research_lab.engine.scheduler import EventQueue, EventScheduler

CONFIG_HASH = hashlib.sha256(b"stage4.5-computation-parity").hexdigest()
DATASET_ID = DatasetId("stage4.5-fixture")
REVISION_ID = DatasetRevisionId("stage4.5-revision-1")
INSTRUMENT_ID = InstrumentId("BINANCE:BTCUSDT")
SOURCE_ID = SourceId("stage4.5-market-data")


def _event(index: int) -> EventEnvelope:
    event_id = EventId(f"bar-{index}")
    timestamp = TimestampNs((index + 1) * 100)
    payload = MarketDataReferencePayload(
        dataset_id=DATASET_ID,
        dataset_revision_id=REVISION_ID,
        instrument_id=INSTRUMENT_ID,
        source_id=SOURCE_ID,
        source_record_id=f"record-{index}",
        source_revision_id="revision-1",
        event_kind="BAR",
        valid_from_ns=timestamp,
    )
    return EventEnvelope(
        event_id=event_id,
        event_type=EventType.BAR_AVAILABLE,
        source_id=SOURCE_ID,
        ingest_ts_ns=TimestampNs(timestamp.value + 10),
        schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
        payload=payload,
        source_sequence=index,
        available_at_ns=timestamp,
        barrier_ts_ns=timestamp,
        idempotency_key=f"bar-{index}",
        correlation_id=event_id,
        producer_category="market-data",
    )


def _registry_and_bus() -> tuple[EventRegistry, EventBus]:
    registry = build_default_event_registry()
    bus = EventBus(registry)
    bus.register_handler(
        HandlerRegistration(
            "stage4.5-computation",
            frozenset({EventType.BAR_AVAILABLE}),
            0,
            lambda _: HandlerResult("stage4.5-computation"),
        )
    )
    return registry, bus


def _build_world(root: Path, name: str, values: tuple[float, ...]):
    registry, bus = _registry_and_bus()
    scheduler = EventScheduler(bus, EventQueue(registry))
    journal = EventJournal(root / f"{name}.jsonl", registry)
    events = tuple(_event(index) for index, _ in enumerate(values))
    event_by_id = {event.event_id: event for event in events}
    value_by_id = {
        event.event_id: value for event, value in zip(events, values, strict=True)
    }
    mean = RollingMean(3)
    variance = RollingVariance(3, ddof=0)
    ema = ExponentialMovingAverage(0.4)

    def commit(dispatch) -> None:
        event = event_by_id[dispatch.event_id]
        timestamp = event.barrier_ts_ns
        assert timestamp is not None
        value = value_by_id[dispatch.event_id]
        mean.update(value, timestamp.value)
        variance.update(value, timestamp.value)
        ema.update(value, timestamp.value)

    def snapshot_provider() -> StateSnapshot:
        return StateSnapshot(
            schema_version=1,
            scheduler=scheduler.snapshot(),
            application_state={},
            operator_states={
                "mean": mean.snapshot().to_bytes().decode("utf-8"),
                "variance": variance.snapshot().to_bytes().decode("utf-8"),
                "ema": ema.snapshot().to_bytes().decode("utf-8"),
            },
        )

    engine = ReplayEngine(
        scheduler,
        journal,
        commit,
        replay_id=RunId(f"replay-{name}"),
        dataset_revision_ids=(str(REVISION_ID),),
        config_sha256=CONFIG_HASH,
        software_version="stage4.5-test",
        code_revision="stage4.5-test",
        snapshot_provider=snapshot_provider,
    )
    return registry, bus, scheduler, journal, events, engine, snapshot_provider


def _restore_operators(state: dict[str, object]):
    mean_payload = state["mean"]
    variance_payload = state["variance"]
    ema_payload = state["ema"]
    assert isinstance(mean_payload, str)
    assert isinstance(variance_payload, str)
    assert isinstance(ema_payload, str)
    return (
        RollingMean.from_snapshot(OperatorSnapshot.from_bytes(mean_payload.encode("utf-8"))),
        RollingVariance.from_snapshot(
            OperatorSnapshot.from_bytes(variance_payload.encode("utf-8"))
        ),
        ExponentialMovingAverage.from_snapshot(
            OperatorSnapshot.from_bytes(ema_payload.encode("utf-8"))
        ),
    )


def test_future_event_perturbation_cannot_change_pre_cutoff_operator_state(
    tmp_path: Path,
) -> None:
    early_values = (100.0, 102.0, 99.0, 105.0)
    perturbed_values = (*early_values, 9_999.0, -9_999.0)
    cutoff = TimestampNs(400)

    base = _build_world(tmp_path, "base", early_values)
    for event in base[4]:
        base[5].accept(event)
    base_report = base[5].run(
        mode=ReplayMode.PARTIAL_DIAGNOSTIC,
        through_timestamp_ns=cutoff,
    )
    base_state = base[6]().operator_states

    perturbed = _build_world(tmp_path, "perturbed", perturbed_values)
    for event in perturbed[4]:
        perturbed[5].accept(event)
    perturbed_report = perturbed[5].run(
        mode=ReplayMode.PARTIAL_DIAGNOSTIC,
        through_timestamp_ns=cutoff,
    )
    perturbed_state = perturbed[6]().operator_states

    assert base_report.processed_event_count == 4
    assert base_report.complete
    assert perturbed_report.processed_event_count == 4
    assert not perturbed_report.complete
    assert perturbed_state == base_state


def test_operator_states_survive_checkpoint_restart_and_match_full_replay(
    tmp_path: Path,
) -> None:
    values = (100.0, 102.0, 99.0, 105.0, 108.0, 104.0)
    world = _build_world(tmp_path, "checkpoint", values)
    registry, bus, scheduler, journal, events, engine, snapshot_provider = world

    for event in events[:3]:
        engine.accept(event)
    initial_report = engine.run()
    assert initial_report.processed_event_count == 3

    committed_sequence = journal.verify().last_sequence
    assert committed_sequence is not None
    checkpoint_snapshot = snapshot_provider()
    store = CheckpointStore(tmp_path / "checkpoints", registry)
    bundle = store.create(
        checkpoint_snapshot,
        run_id=RunId("stage4.5-checkpoint-run"),
        experiment_id=None,
        last_committed_journal_sequence=committed_sequence,
        last_committed_event_id=events[2].event_id,
        config_sha256=CONFIG_HASH,
        dataset_revision_ids=(str(REVISION_ID),),
        code_revision="stage4.5-test",
        component_schema_versions=(("scheduler", 1), ("state", 1)),
        journal=journal,
    )

    engine.checkpoint_origin = bundle.manifest.checkpoint_id
    for event in events[3:]:
        engine.accept(event)
    continuation = engine.run(
        mode=ReplayMode.CHECKPOINT,
        after_journal_sequence=committed_sequence,
    )
    assert continuation.processed_event_count == 3
    uninterrupted_state = snapshot_provider().operator_states

    compatibility = ReplayCompatibility(
        config_sha256=CONFIG_HASH,
        dataset_revision_ids=(str(REVISION_ID),),
        supported_component_schema_versions=(("scheduler", 1), ("state", 1)),
        code_revision="stage4.5-test",
        require_exact_code_revision=True,
    )
    recovery = RecoveryManager(store, journal).recover(compatibility)
    assert recovery.checkpoint is not None
    assert recovery.checkpoint.manifest.checkpoint_id == bundle.manifest.checkpoint_id
    restored_scheduler = recovery.restore_scheduler(bus)
    restored_mean, restored_variance, restored_ema = _restore_operators(
        recovery.checkpoint.snapshot.operator_states
    )
    restored_events = {event.event_id: event for event in events}
    restored_values = {
        event.event_id: value for event, value in zip(events, values, strict=True)
    }

    def resumed_commit(dispatch) -> None:
        event = restored_events[dispatch.event_id]
        assert event.barrier_ts_ns is not None
        value = restored_values[dispatch.event_id]
        restored_mean.update(value, event.barrier_ts_ns.value)
        restored_variance.update(value, event.barrier_ts_ns.value)
        restored_ema.update(value, event.barrier_ts_ns.value)

    def resumed_snapshot() -> StateSnapshot:
        return StateSnapshot(
            1,
            restored_scheduler.snapshot(),
            {},
            {
                "mean": restored_mean.snapshot().to_bytes().decode("utf-8"),
                "variance": restored_variance.snapshot().to_bytes().decode("utf-8"),
                "ema": restored_ema.snapshot().to_bytes().decode("utf-8"),
            },
        )

    resumed = ReplayEngine(
        restored_scheduler,
        journal,
        resumed_commit,
        replay_id=RunId("stage4.5-resumed-run"),
        dataset_revision_ids=(str(REVISION_ID),),
        config_sha256=CONFIG_HASH,
        software_version="stage4.5-test",
        code_revision="stage4.5-test",
        checkpoint_origin=bundle.manifest.checkpoint_id,
        snapshot_provider=resumed_snapshot,
    )
    resumed_report = resumed.run(
        mode=ReplayMode.CHECKPOINT,
        after_journal_sequence=committed_sequence,
    )
    assert resumed_report.processed_event_count == 3
    assert resumed_snapshot().operator_states == uninterrupted_state

    full = _build_world(tmp_path, "full", values)
    for event in full[4]:
        full[5].accept(event)
    full_report = full[5].run(mode=ReplayMode.FULL)
    assert full_report.processed_event_count == len(values)
    assert full[6]().operator_states == uninterrupted_state
