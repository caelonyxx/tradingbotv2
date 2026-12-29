"""Unit tests for the Stage 5 feature framework contracts."""

from dataclasses import replace
from decimal import Decimal

import pytest

from momentum_research_lab.computation import NumericalTolerance, compare_float64
from momentum_research_lab.config.models import FeatureLibraryConfig, MomentumStrategyConfig
from momentum_research_lab.data.storage.query import DatasetQuery
from momentum_research_lab.domain.enums import DatasetStatus, EventType, MarketDataInterval
from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    EventId,
    InstrumentId,
    RunId,
    SourceId,
    VenueId,
)
from momentum_research_lab.domain.market_data import DailyBar
from momentum_research_lab.domain.primitives import Price, Quantity, TimestampNs
from momentum_research_lab.engine.events.dispatcher import EventBus
from momentum_research_lab.engine.events.identifiers import market_data_event_id
from momentum_research_lab.engine.events.payloads import MarketDataReferencePayload, SystemPayload
from momentum_research_lab.features.base import FeatureComputation, FeatureStateSnapshot
from momentum_research_lab.features.cache import FeatureCache, FeatureCacheKey
from momentum_research_lab.features.dependency_graph import FeatureDependencyGraph
from momentum_research_lab.features.event_handler import (
    FeatureBarCloseHandler,
    PinnedRevisionBarResolver,
)
from momentum_research_lab.features.events import (
    FeatureInvalidatedPayload,
    FeatureUpdatedPayload,
    build_stage5_event_registry,
    feature_invalidated_event,
    feature_updated_event,
    publish_feature_batch,
)
from momentum_research_lab.features.execution_context import FeatureContext, FeatureObservation
from momentum_research_lab.features.identifiers import FeatureId
from momentum_research_lab.features.lineage import FeatureLineage
from momentum_research_lab.features.metadata import (
    AvailabilityPolicy,
    FeatureCategory,
    FeatureDependency,
    FeatureMetadata,
    FeatureValueType,
    MissingDataPolicy,
    WindowSemantics,
)
from momentum_research_lab.features.orchestration import (
    FeatureBatch,
    FeatureOrchestrator,
    FeatureStateKey,
)
from momentum_research_lab.features.parameters import (
    FeatureParameterSchema,
    ParameterConstraint,
    ParameterField,
    ParameterRelation,
    ParameterType,
)
from momentum_research_lab.features.registry import (
    FeatureRegistry,
    FeatureRegistrySnapshot,
)
from momentum_research_lab.features.validity import FeatureValidity, FeatureValidityStatus

DAY_NS = 86_400_000_000_000


class CounterState:
    def __init__(self, count: int) -> None:
        self.count = count

    def snapshot(self) -> FeatureStateSnapshot:
        return FeatureStateSnapshot(1, (), (("count", self.count),))


class DummyFeature:
    implementation_version = "test-implementation-1"
    reference_id = "test-independent-reference-1"

    def __init__(
        self,
        feature_id: str,
        *,
        dependencies: tuple[FeatureDependency, ...] = (),
        stateful: bool = False,
        valid: bool = True,
    ) -> None:
        self.metadata = FeatureMetadata(
            FeatureId(feature_id),
            "1.0.0",
            feature_id,
            "test feature",
            FeatureCategory.PRICE,
            FeatureValueType.NUMERIC,
            "USDT",
            dependencies,
            ("close",),
            0,
            1,
            WindowSemantics.CONSECUTIVE_DAILY_OBSERVATIONS,
            stateful,
            "1d",
            MissingDataPolicy.REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS,
            AvailabilityPolicy.MAXIMUM_INPUT_AVAILABILITY,
            "float64",
            "default",
            "tests.unit.features.test_feature_framework.DummyFeature",
            "test formula",
        )
        self.valid = valid

    def initialize(self, observation):
        return CounterState(0) if self.metadata.stateful else None

    def update(self, observation, dependencies, state):
        count = 1 if state is None else state.count + 1
        if not self.valid:
            return FeatureComputation(
                None,
                FeatureValidity(FeatureValidityStatus.INVALID_INPUT, "BAD_BAR", "bad bar"),
                1,
                1,
                1,
                CounterState(count) if self.metadata.stateful else None,
            )
        return FeatureComputation(
            float(observation.bar.close.amount),
            FeatureValidity(FeatureValidityStatus.VALID),
            1,
            1,
            1,
            CounterState(count) if self.metadata.stateful else None,
        )

    def restore_state(self, snapshot: FeatureStateSnapshot) -> CounterState:
        values = dict(snapshot.scalar_state)
        return CounterState(int(values["count"]))


def make_observation(
    instrument: str = "BTCUSDT",
    *,
    day: int = 1,
    event: str = "bar-1",
) -> FeatureObservation:
    start = (day - 1) * DAY_NS
    end = day * DAY_NS
    available = end + 1
    bar = DailyBar(
        InstrumentId(instrument),
        VenueId("binance_spot"),
        MarketDataInterval.ONE_DAY,
        TimestampNs(start),
        TimestampNs(end),
        TimestampNs(available),
        Price(Decimal("100")),
        Price(Decimal("105")),
        Price(Decimal("95")),
        Price(Decimal("100")),
        Quantity(Decimal("10")),
        SourceId("binance"),
        f"revision-{day}",
        quote_volume=Decimal("1000"),
    )
    context = FeatureContext(
        InstrumentId(instrument),
        VenueId("binance_spot"),
        MarketDataInterval.ONE_DAY,
        TimestampNs(end),
        TimestampNs(available),
        DatasetId("daily-bars"),
        DatasetRevisionId("revision-a"),
        RunId("run-1"),
        EventId(event),
        "a" * 64,
        "1.0.0",
        "b" * 64,
        "numeric-v1",
        True,
    )
    return FeatureObservation(bar, context, f"source-record-{day}")


def register(registry: FeatureRegistry, feature: DummyFeature):
    return registry.register(feature, FeatureParameterSchema())


def test_validity_status_requires_reason_for_invalid_and_none_for_valid() -> None:
    assert FeatureValidity(FeatureValidityStatus.VALID).is_valid
    with pytest.raises(ValueError):
        FeatureValidity(FeatureValidityStatus.MISSING_OBSERVATION)
    with pytest.raises(ValueError):
        FeatureValidity(FeatureValidityStatus.VALID, "NO", "reason")


def test_metadata_rejects_incomplete_and_duplicate_dependencies() -> None:
    feature = DummyFeature("f.one")
    with pytest.raises(ValueError):
        replace(feature.metadata, feature_name=" ")
    dep = FeatureDependency(FeatureId("f.base"), "1.0.0")
    with pytest.raises(ValueError):
        replace(feature.metadata, dependencies=(dep, dep))
    with pytest.raises(ValueError):
        replace(feature.metadata, lookback_count=2, warmup_count=1)


def test_parameter_validation_hash_and_cross_parameter_constraints() -> None:
    schema = FeatureParameterSchema(
        (
            ParameterField("fast", ParameterType.INTEGER, 5, minimum=1),
            ParameterField("slow", ParameterType.INTEGER, 20, minimum=2),
        ),
        (ParameterConstraint("fast", ParameterRelation.LESS_THAN, "slow"),),
    )
    assert schema.parameter_hash({"slow": 20, "fast": 5}) == schema.parameter_hash(
        {"fast": 5, "slow": 20}
    )
    with pytest.raises(ValueError):
        schema.validate({"fast": 20, "slow": 10})
    with pytest.raises(ValueError):
        schema.validate({"fast": 1, "slow": 2, "extra": 3})
    with pytest.raises(ValueError):
        FeatureParameterSchema((ParameterField("x", ParameterType.INTEGER, True),)).validate()


def test_registry_rejects_duplicate_and_orders_categories() -> None:
    registry = FeatureRegistry()
    one = DummyFeature("f.one")
    two = DummyFeature("f.two")
    register(registry, two)
    register(registry, one)
    assert [str(item.feature_id) for item in registry.all()] == ["f.one", "f.two"]
    assert registry.versions(FeatureId("f.one")) == ("1.0.0",)
    assert registry.by_category(FeatureCategory.PRICE) == registry.all()
    with pytest.raises(ValueError):
        register(registry, one)
    with pytest.raises(LookupError):
        registry.get(FeatureId("missing"), "1.0.0")


def test_dependency_graph_is_deterministic_and_rejects_missing_or_cycle() -> None:
    base = DummyFeature("f.base")
    child = DummyFeature("f.child", dependencies=(FeatureDependency(FeatureId("f.base"), "1.0.0"),))
    registry = FeatureRegistry()
    register(registry, child)
    register(registry, base)
    graph = FeatureDependencyGraph(registry.all())
    assert [str(item.feature_id) for item in graph.ordered] == ["f.base", "f.child"]
    with pytest.raises(ValueError, match="missing feature dependency"):
        FeatureDependencyGraph((registry.get(FeatureId("f.child"), "1.0.0"),))
    cycle_registry = FeatureRegistry()
    register(
        cycle_registry,
        DummyFeature("f.a", dependencies=(FeatureDependency(FeatureId("f.b"), "1.0.0"),)),
    )
    register(
        cycle_registry,
        DummyFeature("f.b", dependencies=(FeatureDependency(FeatureId("f.a"), "1.0.0"),)),
    )
    with pytest.raises(ValueError, match="cycle"):
        FeatureDependencyGraph(cycle_registry.all())


def test_orchestrator_state_isolated_by_instrument_and_duplicate_event_is_idempotent() -> None:
    registry = FeatureRegistry()
    register(registry, DummyFeature("f.counter", stateful=True))
    engine = FeatureOrchestrator(registry)
    first = make_observation("BTCUSDT", event="btc-1")
    result = engine.process(first, computed_at_ns=first.context.available_at_ns)
    assert result.results[0].value == 100.0
    assert engine.process(first, computed_at_ns=first.context.available_at_ns) == result
    second = make_observation("ETHUSDT", event="eth-1")
    engine.process(second, computed_at_ns=second.context.available_at_ns)
    assert len(engine.state_keys) == 2
    with pytest.raises(ValueError, match="reused"):
        changed = replace(first, source_record_id="different-record")
        engine.process(changed, computed_at_ns=first.context.available_at_ns)


def test_orchestrator_enforces_availability_and_dependency_validity() -> None:
    registry = FeatureRegistry()
    register(registry, DummyFeature("f.bad", valid=False))
    register(
        registry,
        DummyFeature("f.child", dependencies=(FeatureDependency(FeatureId("f.bad"), "1.0.0"),)),
    )
    engine = FeatureOrchestrator(registry)
    observation = make_observation()
    with pytest.raises(ValueError, match="precedes"):
        engine.process(observation, computed_at_ns=TimestampNs(DAY_NS))
    batch = engine.process(observation, computed_at_ns=observation.context.available_at_ns)
    assert batch.results[0].validity.status is FeatureValidityStatus.INVALID_INPUT
    assert batch.results[1].validity.status is FeatureValidityStatus.DEPENDENCY_INVALID
    assert batch.results[1].value is None


def test_state_snapshot_round_trip_and_tamper_detection() -> None:
    registry = FeatureRegistry()
    register(registry, DummyFeature("f.counter", stateful=True))
    engine = FeatureOrchestrator(registry)
    observation = make_observation()
    engine.process(observation, computed_at_ns=observation.context.available_at_ns)
    key = engine.state_keys[0]
    snapshot = engine.snapshot(
        key,
    )
    restored = FeatureOrchestrator(registry)
    restored.restore(snapshot)
    assert restored.state_keys == (key,)
    with pytest.raises(ValueError, match="already applied"):
        restored.process(observation, computed_at_ns=observation.context.available_at_ns)
    assert dict(restored.snapshot(key).scalar_state)["count"] == 1
    with pytest.raises(ValueError, match="digest"):
        replace(snapshot, last_processed_event_id="tampered")


def test_cache_identity_and_revision_invalidation() -> None:
    registry = FeatureRegistry()
    register(registry, DummyFeature("f.value"))
    engine = FeatureOrchestrator(registry)
    observation = make_observation()
    result = engine.process(
        observation, computed_at_ns=observation.context.available_at_ns
    ).results[0]
    lineage = FeatureLineage(
        str(observation.context.event_id),
        str(observation.context.dataset_id),
        str(observation.context.dataset_revision_id),
        observation.source_record_id,
        (),
    )
    key = FeatureCacheKey(
        result.feature_id,
        result.feature_version,
        result.parameter_hash,
        result.configuration_hash,
        str(result.instrument_id),
        result.observation_ts_ns.value,
        str(result.dataset_id),
        str(result.dataset_revision_id),
        lineage.digest,
        "numeric-v1",
        result.implementation_version,
    )
    cache = FeatureCache()
    cache.put(key, result)
    assert cache.get(key) == result
    assert cache.invalidate_revision(str(result.dataset_revision_id)) == 1
    assert cache.get(key) is None


def test_feature_events_use_typed_stage5_payloads() -> None:
    registry = build_stage5_event_registry()
    parent = EventId("parent-event")
    timestamp = TimestampNs(DAY_NS + 1)
    payload = FeatureUpdatedPayload(
        "result-id",
        FeatureId("price.close"),
        "1.0.0",
        InstrumentId("BTCUSDT"),
        TimestampNs(DAY_NS),
        timestamp,
        FeatureValidityStatus.VALID,
        "c" * 64,
        parent,
    )
    event = EventEnvelope(
        EventId("feature-event"),
        EventType.FEATURE_UPDATED,
        SourceId("feature-engine"),
        timestamp,
        3,
        payload,
        available_at_ns=timestamp,
        barrier_ts_ns=timestamp,
        causation_id=parent,
        producer_category="feature-engine",
    )
    assert registry.validate(event).payload_type is FeatureUpdatedPayload
    invalidation = FeatureInvalidatedPayload(
        FeatureId("price.close"),
        InstrumentId("BTCUSDT"),
        TimestampNs(DAY_NS),
        "source gap",
        parent,
        "price.close@1.0.0",
    )
    assert invalidation.invalidation_reason == "source gap"


def test_stage5_configs_are_typed_and_validate_ranges() -> None:
    assert FeatureLibraryConfig().ewma_decay == Decimal("0.94")
    assert MomentumStrategyConfig().lookback_period == 28
    with pytest.raises(ValueError):
        FeatureLibraryConfig(ewma_decay=Decimal("1"))
    with pytest.raises(ValueError):
        MomentumStrategyConfig(lookback_period=0)


def test_numerical_comparator_has_explicit_zero_and_nonfinite_behavior() -> None:
    assert compare_float64(0.0, 1e-15).equivalent
    assert not compare_float64(1.0, 1.0001).equivalent
    assert not compare_float64(float("nan"), 1.0).equivalent
    with pytest.raises(ValueError):
        NumericalTolerance(relative=-1)


def test_feature_context_and_observation_reject_timestamp_or_identity_mismatch() -> None:
    observation = make_observation()
    with pytest.raises(ValueError, match="available"):
        replace(observation.context, available_at_ns=TimestampNs(DAY_NS - 1))
    with pytest.raises(ValueError, match="instrument"):
        replace(observation, bar=replace(observation.bar, instrument_id=InstrumentId("ETHUSDT")))


def test_feature_result_rejects_invalid_value_and_output_type_mismatch() -> None:
    observation = make_observation()
    feature = DummyFeature("f.result")
    registry = FeatureRegistry()
    registration = register(registry, feature)
    engine = FeatureOrchestrator(registry)
    result = engine.process(
        observation, computed_at_ns=observation.context.available_at_ns
    ).results[0]
    with pytest.raises(ValueError, match="substitute"):
        replace(
            result,
            validity=FeatureValidity(FeatureValidityStatus.INVALID_INPUT, "BAD", "bad input"),
        )
    with pytest.raises(ValueError, match="number"):
        replace(result, value="not numeric")
    assert result.parameter_hash == registration.parameter_hash


def test_feature_cache_reuses_stateless_results_without_changing_values() -> None:
    registry = FeatureRegistry()
    register(registry, DummyFeature("f.cached"))
    cache = FeatureCache()
    observation = make_observation()
    first = FeatureOrchestrator(registry, cache)
    expected = first.process(
        observation, computed_at_ns=observation.context.available_at_ns
    ).results[0]
    second = FeatureOrchestrator(registry, cache)
    actual = second.process(
        observation, computed_at_ns=observation.context.available_at_ns
    ).results[0]
    assert actual == expected


def test_feature_snapshot_and_cache_reject_incompatible_identity() -> None:
    registry = FeatureRegistry()
    register(registry, DummyFeature("f.counter", stateful=True))
    engine = FeatureOrchestrator(registry)
    observation = make_observation()
    engine.process(observation, computed_at_ns=observation.context.available_at_ns)
    snapshot = engine.snapshot(engine.state_keys[0])
    with pytest.raises(ValueError, match="schema"):
        replace(snapshot, schema_version=2)
    with pytest.raises(ValueError, match="digest"):
        replace(snapshot, parameter_hash="d" * 64)

    stateless_registry = FeatureRegistry()
    register(stateless_registry, DummyFeature("f.cache"))
    stateless_engine = FeatureOrchestrator(stateless_registry)
    result = stateless_engine.process(
        observation, computed_at_ns=observation.context.available_at_ns
    ).results[0]
    key = FeatureCacheKey(
        result.feature_id,
        result.feature_version,
        result.parameter_hash,
        result.configuration_hash,
        str(result.instrument_id),
        result.observation_ts_ns.value,
        str(result.dataset_id),
        str(result.dataset_revision_id),
        result.lineage_digest,
        "numeric-v1",
        result.implementation_version,
    )
    with pytest.raises(ValueError, match="parameter hash"):
        FeatureCache().put(replace(key, parameter_hash="e" * 64), result)


def test_feature_state_snapshot_and_lineage_reject_duplicate_identity() -> None:
    with pytest.raises(ValueError, match="unique"):
        FeatureStateSnapshot(1, (), (("n", 1), ("n", 2)))
    with pytest.raises(ValueError, match="unique"):
        FeatureLineage("event", "dataset", "revision", "record", ("x", "x"))


def test_feature_registry_rejects_wrong_version_dependency() -> None:
    registry = FeatureRegistry()
    register(
        registry,
        DummyFeature("f.child", dependencies=(FeatureDependency(FeatureId("f.parent"), "2.0.0"),)),
    )
    register(registry, DummyFeature("f.parent"))
    with pytest.raises(ValueError, match="missing feature dependency"):
        FeatureDependencyGraph(registry.all())


def test_feature_invalidation_event_payload_validates_and_registers() -> None:
    event_registry = build_stage5_event_registry()
    parent = EventId("source-gap")
    payload = FeatureInvalidatedPayload(
        FeatureId("price.close"),
        InstrumentId("BTCUSDT"),
        TimestampNs(DAY_NS),
        "missing daily bar",
        parent,
        "price.close@1.0.0",
    )
    event = EventEnvelope(
        EventId("invalidate-event"),
        EventType.FEATURE_INVALIDATED,
        SourceId("feature-engine"),
        TimestampNs(DAY_NS + 1),
        3,
        payload,
        available_at_ns=TimestampNs(DAY_NS + 1),
        barrier_ts_ns=TimestampNs(DAY_NS + 1),
        causation_id=parent,
        producer_category="feature-engine",
    )
    assert event_registry.validate(event).payload_type is FeatureInvalidatedPayload
    with pytest.raises(ValueError):
        FeatureInvalidatedPayload(
            FeatureId("price.close"),
            InstrumentId("BTCUSDT"),
            TimestampNs(DAY_NS),
            " ",
            parent,
            "dep",
        )


def test_feature_metadata_and_parameter_schema_reject_invalid_definitions() -> None:
    feature = DummyFeature("f.invalid")
    with pytest.raises(ValueError):
        replace(feature.metadata, numerical_dtype="float32")
    with pytest.raises(ValueError):
        FeatureParameterSchema(
            (
                ParameterField("x", ParameterType.INTEGER, 1),
                ParameterField("x", ParameterType.INTEGER, 2),
            )
        )
    with pytest.raises(ValueError):
        ParameterField("x", ParameterType.INTEGER, 1, minimum=5, maximum=2)


def test_feature_orchestrator_requires_state_for_stateful_feature() -> None:
    class MissingStateFeature(DummyFeature):
        def update(self, observation, dependencies, state):
            return FeatureComputation(
                1.0, FeatureValidity(FeatureValidityStatus.VALID), 1, 1, 1, None
            )

    registry = FeatureRegistry()
    register(registry, MissingStateFeature("f.no-state", stateful=True))
    observation = make_observation()
    with pytest.raises(ValueError, match="must return state"):
        FeatureOrchestrator(registry).process(
            observation, computed_at_ns=observation.context.available_at_ns
        )


def test_registry_snapshot_is_stable_and_feature_events_are_causal() -> None:
    registry = FeatureRegistry()
    register(registry, DummyFeature("f.snapshot"))
    snapshot = registry.snapshot()
    assert snapshot.schema_version == 1
    assert snapshot.registrations[0][:3] == (
        "f.snapshot",
        "1.0.0",
        registry.all()[0].parameter_hash,
    )
    assert snapshot.registrations[0][3:5] == (
        "test-implementation-1",
        "test-independent-reference-1",
    )

    observation = make_observation()
    feature_registry = FeatureRegistry()
    register(feature_registry, DummyFeature("f.event"))
    result = (
        FeatureOrchestrator(feature_registry)
        .process(observation, computed_at_ns=observation.context.available_at_ns)
        .results[0]
    )
    parent = EventEnvelope(
        EventId("source-parent"),
        EventType.BAR_CLOSE,
        SourceId("binance"),
        observation.context.available_at_ns,
        3,
        SystemPayload("source"),
        available_at_ns=observation.context.available_at_ns,
        barrier_ts_ns=observation.context.available_at_ns,
    )
    updated = feature_updated_event(
        result,
        parent_event=parent,
        computed_at_ns=observation.context.available_at_ns,
        derived_ordinal=0,
    )
    assert updated.causation_id == parent.event_id
    assert updated.event_type is EventType.FEATURE_UPDATED
    invalidated = feature_invalidated_event(
        feature_id=FeatureId("f.event"),
        instrument_id=InstrumentId("BTCUSDT"),
        affected_observation_ts_ns=observation.context.observation_ts_ns,
        invalidation_reason="missing dependency",
        dependency_reference="f.base@1.0.0",
        parent_event=parent,
        computed_at_ns=observation.context.available_at_ns,
        derived_ordinal=1,
    )
    assert invalidated.causation_id == parent.event_id
    assert invalidated.event_type is EventType.FEATURE_INVALIDATED


def test_state_isolated_by_dataset_revision() -> None:
    registry = FeatureRegistry()
    register(registry, DummyFeature("f.revision", stateful=True))
    engine = FeatureOrchestrator(registry)
    first = make_observation(event="revision-a")
    engine.process(first, computed_at_ns=first.context.available_at_ns)
    second = make_observation(event="revision-b")
    second = replace(
        second,
        context=replace(second.context, dataset_revision_id=DatasetRevisionId("revision-b")),
    )
    engine.process(second, computed_at_ns=second.context.available_at_ns)
    assert len(engine.state_keys) == 2


def test_contiguous_daily_gap_invalidates_and_restarts_warmup() -> None:
    registry = FeatureRegistry()
    register(registry, DummyFeature("f.gap", stateful=True))
    engine = FeatureOrchestrator(registry)
    first = make_observation(day=1, event="gap-day-1")
    engine.process(first, computed_at_ns=first.context.available_at_ns)
    gap = make_observation(day=3, event="gap-day-3")
    gap_result = engine.process(gap, computed_at_ns=gap.context.available_at_ns).results[0]
    assert gap_result.validity.status is FeatureValidityStatus.MISSING_OBSERVATION
    assert gap_result.value is None
    next_day = make_observation(day=4, event="gap-day-4")
    restarted = engine.process(next_day, computed_at_ns=next_day.context.available_at_ns).results[0]
    assert restarted.validity.status is FeatureValidityStatus.VALID
    assert engine.state_keys


def test_missing_required_market_field_is_invalid_and_not_imputed() -> None:
    feature = DummyFeature("f.quote-volume")
    feature.metadata = replace(feature.metadata, required_market_fields=("quote_volume",))
    registry = FeatureRegistry()
    register(registry, feature)
    observation = make_observation()
    observation = replace(observation, bar=replace(observation.bar, quote_volume=None))
    result = (
        FeatureOrchestrator(registry)
        .process(observation, computed_at_ns=observation.context.available_at_ns)
        .results[0]
    )
    assert result.validity.status is FeatureValidityStatus.INVALID_INPUT
    assert result.value is None
    with pytest.raises(ValueError, match="unsupported canonical"):
        replace(feature.metadata, required_market_fields=("future_adjusted_close",))


def _feature_result():
    registry = FeatureRegistry()
    register(registry, DummyFeature("f.coverage"))
    observation = make_observation()
    return (
        FeatureOrchestrator(registry)
        .process(observation, computed_at_ns=observation.context.available_at_ns)
        .results[0]
    )


def _cache_key(result):
    return FeatureCacheKey(
        result.feature_id,
        result.feature_version,
        result.parameter_hash,
        result.configuration_hash,
        str(result.instrument_id),
        result.observation_ts_ns.value,
        str(result.dataset_id),
        str(result.dataset_revision_id),
        result.lineage_digest,
        result.numerical_policy_version,
        result.implementation_version,
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("feature_version", ""),
        ("configuration_hash", ""),
        ("instrument_id", ""),
        ("dataset_id", ""),
        ("dataset_revision_id", ""),
        ("numerical_policy_version", ""),
        ("implementation_version", ""),
    ],
)
def test_cache_key_rejects_empty_identity_fields(field, value) -> None:
    with pytest.raises(ValueError):
        replace(_cache_key(_feature_result()), **{field: value})


def test_cache_key_rejects_negative_timestamp_and_invalid_hashes() -> None:
    key = _cache_key(_feature_result())
    with pytest.raises(ValueError):
        replace(key, observation_ts_ns=-1)
    with pytest.raises(ValueError):
        replace(key, parameter_hash="x" * 64)
    with pytest.raises(ValueError):
        replace(key, configuration_hash="x" * 64)
    with pytest.raises(ValueError):
        replace(key, lineage_digest="x" * 64)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("feature_id", FeatureId("f.other"), "feature identity"),
        ("feature_version", "2.0.0", "feature identity"),
        ("parameter_hash", "c" * 64, "parameter hash"),
        ("configuration_hash", "e" * 64, "configuration hash"),
        ("numerical_policy_version", "other-policy", "numerical policy"),
        ("instrument_id", "ETHUSDT", "instrument"),
        ("observation_ts_ns", DAY_NS + 1, "timestamp"),
        ("dataset_id", "other-dataset", "dataset"),
        ("dataset_revision_id", "other-revision", "revision"),
        ("lineage_digest", "d" * 64, "lineage"),
        ("implementation_version", "other-build", "implementation"),
    ],
)
def test_cache_put_rejects_each_identity_mismatch(field, value, message) -> None:
    result = _feature_result()
    key = replace(_cache_key(result), **{field: value})
    with pytest.raises(ValueError, match=message):
        FeatureCache().put(key, result)


def test_cache_empty_lookup_length_and_revision_noop() -> None:
    cache = FeatureCache()
    key = _cache_key(_feature_result())
    assert cache.get(key) is None
    assert len(cache) == 0
    assert cache.invalidate_revision("not-this-revision") == 0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("configuration_hash", "x" * 64),
        ("parameter_hash", "x" * 64),
    ],
)
def test_feature_context_rejects_invalid_hashes(field, value) -> None:
    observation = make_observation()
    with pytest.raises(ValueError, match="SHA-256"):
        replace(observation.context, **{field: value})


@pytest.mark.parametrize(
    ("field", "value"),
    [("feature_version", ""), ("numerical_policy_version", "")],
)
def test_feature_context_rejects_empty_versions(field, value) -> None:
    observation = make_observation()
    with pytest.raises(ValueError, match="nonempty"):
        replace(observation.context, **{field: value})


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("venue_id", VenueId("other"), "venue"),
        ("interval", "1h", "interval"),
        ("bar_end_ns", TimestampNs(DAY_NS - 1), "bar end"),
        ("available_at_ns", TimestampNs(DAY_NS + 2), "availability"),
    ],
)
def test_feature_observation_rejects_all_bar_context_mismatches(field, value, message) -> None:
    observation = make_observation()
    changed_bar = replace(observation.bar, **{field: value})
    with pytest.raises(ValueError, match=message):
        replace(observation, bar=changed_bar)


def test_feature_observation_rejects_empty_source_record_identity() -> None:
    observation = make_observation()
    with pytest.raises(ValueError, match="source_record_id"):
        replace(observation, source_record_id=" ")


def test_feature_dependency_and_registry_snapshot_reject_invalid_values() -> None:
    with pytest.raises(ValueError):
        FeatureDependency(FeatureId("f.dep"), " ")
    with pytest.raises(ValueError):
        FeatureRegistrySnapshot(2, ())
    with pytest.raises(ValueError):
        FeatureRegistrySnapshot(1, (("z", "1", "a", "b", "c", "d"), ("a", "1", "a", "b", "c", "d")))
    assert FeatureRegistry().snapshot().digest


def test_feature_lineage_rejects_missing_source_identity() -> None:
    with pytest.raises(ValueError):
        FeatureLineage("", "dataset", "revision", "record", ())
    with pytest.raises(ValueError):
        FeatureLineage("event", "dataset", "revision", " ", ())


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("feature_result_id", "x" * 64, "feature_result_id"),
        ("available_at_ns", TimestampNs(DAY_NS - 1), "availability"),
        ("computed_at_ns", TimestampNs(DAY_NS), "computed"),
        ("parameter_hash", "x" * 64, "parameter_hash"),
        ("configuration_hash", "x" * 64, "configuration_hash"),
        ("lineage_digest", "x" * 64, "lineage_digest"),
        ("unit", "", "metadata"),
        ("feature_version", "", "metadata"),
        ("implementation_version", "", "metadata"),
        ("numerical_policy_version", "", "metadata"),
        ("input_count", -1, "counts"),
        ("warmup_required", -1, "counts"),
        ("warmup_observed", -1, "counts"),
    ],
)
def test_feature_result_rejects_invalid_contract_fields(field, value, message) -> None:
    with pytest.raises(ValueError, match=message):
        replace(_feature_result(), **{field: value})


@pytest.mark.parametrize(
    ("value", "message"),
    [(None, "must contain a value"), (True, "number"), ("NaN", "number"), (float("inf"), "finite")],
)
def test_numeric_feature_result_rejects_invalid_value_types(value, message) -> None:
    with pytest.raises(ValueError, match=message):
        replace(_feature_result(), value=value)


@pytest.mark.parametrize(
    ("value_type", "value", "message"),
    [
        (FeatureValueType.INTEGER, True, "integer"),
        (FeatureValueType.INTEGER, 1.0, "integer"),
        (FeatureValueType.BOOLEAN, 1, "boolean"),
        (FeatureValueType.CATEGORICAL, 1, "categorical"),
    ],
)
def test_non_numeric_feature_result_types_are_enforced(value_type, value, message) -> None:
    with pytest.raises(ValueError, match=message):
        replace(_feature_result(), value_type=value_type, value=value)


def test_feature_result_rejects_invalid_status_with_value_and_valid_status_without_value() -> None:
    result = _feature_result()
    with pytest.raises(ValueError, match="substitute"):
        replace(
            result,
            validity=FeatureValidity(FeatureValidityStatus.INVALID_INPUT, "BAD", "bad input"),
        )
    with pytest.raises(ValueError, match="must contain a value"):
        replace(result, value=None)


def test_feature_snapshot_rejects_empty_identity_and_negative_timestamp() -> None:
    registry = FeatureRegistry()
    register(registry, DummyFeature("f.snapshot-validation", stateful=True))
    engine = FeatureOrchestrator(registry)
    observation = make_observation()
    engine.process(observation, computed_at_ns=observation.context.available_at_ns)
    snapshot = engine.snapshot(engine.state_keys[0])
    with pytest.raises(ValueError, match="nonempty"):
        replace(snapshot, feature_version="")
    with pytest.raises(ValueError, match="nonempty"):
        replace(snapshot, implementation_version="")
    with pytest.raises(ValueError, match="SHA-256"):
        replace(snapshot, configuration_hash="z" * 64)
    with pytest.raises(ValueError, match="nonnegative"):
        replace(snapshot, last_observation_ts_ns=-1)
    with pytest.raises(ValueError, match="SHA-256"):
        replace(snapshot, state_digest="z" * 64)


def test_feature_orchestrator_rejects_stateless_restore_and_parameter_mismatch() -> None:
    stateful_registry = FeatureRegistry()
    register(stateful_registry, DummyFeature("f.restore", stateful=True))
    stateful_engine = FeatureOrchestrator(stateful_registry)
    observation = make_observation()
    stateful_engine.process(observation, computed_at_ns=observation.context.available_at_ns)
    snapshot = stateful_engine.snapshot(stateful_engine.state_keys[0])
    changed_registry = FeatureRegistry()
    changed_registry.register(
        DummyFeature("f.restore", stateful=True),
        FeatureParameterSchema((ParameterField("p", ParameterType.INTEGER, 1),)),
        {"p": 2},
    )
    with pytest.raises(ValueError, match="parameter hash"):
        FeatureOrchestrator(changed_registry).restore(snapshot)

    class ChangedImplementation(DummyFeature):
        implementation_version = "test-implementation-2"

    implementation_registry = FeatureRegistry()
    register(implementation_registry, ChangedImplementation("f.restore", stateful=True))
    with pytest.raises(ValueError, match="implementation version"):
        FeatureOrchestrator(implementation_registry).restore(snapshot)

    restored_for_config = FeatureOrchestrator(stateful_registry)
    restored_for_config.restore(snapshot)
    changed_config_observation = replace(
        observation,
        context=replace(observation.context, configuration_hash="b" * 64),
    )
    with pytest.raises(ValueError, match="compatibility identity"):
        restored_for_config.process(
            changed_config_observation,
            computed_at_ns=changed_config_observation.context.available_at_ns,
        )

    restored_for_policy = FeatureOrchestrator(stateful_registry)
    restored_for_policy.restore(snapshot)
    changed_policy_observation = replace(
        observation,
        context=replace(observation.context, numerical_policy_version="numeric-v2"),
    )
    with pytest.raises(ValueError, match="compatibility identity"):
        restored_for_policy.process(
            changed_policy_observation,
            computed_at_ns=changed_policy_observation.context.available_at_ns,
        )

    stateless_registry = FeatureRegistry()
    register(stateless_registry, DummyFeature("f.restore"))
    stateless_engine = FeatureOrchestrator(stateless_registry)
    stateless_result = stateless_engine.process(
        observation, computed_at_ns=observation.context.available_at_ns
    ).results[0]
    with pytest.raises(ValueError):
        stateless_engine.restore(snapshot)
    with pytest.raises(KeyError):
        stateless_engine.snapshot(
            FeatureStateKey(
                str(stateless_result.feature_id),
                stateless_result.feature_version,
                stateless_result.parameter_hash,
                str(stateless_result.instrument_id),
                str(stateless_result.dataset_revision_id),
            ),
        )


def test_parameter_fields_enforce_types_ranges_allowed_values_and_relations() -> None:
    with pytest.raises(ValueError):
        ParameterField(" ", ParameterType.STRING, "x")
    with pytest.raises(ValueError):
        ParameterConstraint(" ", ParameterRelation.NOT_EQUAL, 0)
    with pytest.raises(ValueError, match="bounds must be finite"):
        ParameterField("p", ParameterType.NUMBER, Decimal("1"), minimum=Decimal("NaN"))
    cases = (
        (ParameterType.INTEGER, True),
        (ParameterType.NUMBER, False),
        (ParameterType.BOOLEAN, 1),
        (ParameterType.STRING, 1),
        (ParameterType.NUMBER, float("nan")),
        (ParameterType.NUMBER, float("inf")),
        (ParameterType.NUMBER, Decimal("NaN")),
        (ParameterType.NUMBER, Decimal("Infinity")),
    )
    for value_type, value in cases:
        schema = FeatureParameterSchema((ParameterField("p", value_type, 1),))
        with pytest.raises(ValueError):
            schema.validate({"p": value})
    bounded = FeatureParameterSchema(
        (
            ParameterField(
                "p",
                ParameterType.INTEGER,
                2,
                minimum=1,
                maximum=3,
                allowed_values=(1, 2, 3),
            ),
        )
    )
    assert bounded.validate() == {"p": 2}
    for bad in (0, 4, 5):
        with pytest.raises(ValueError):
            bounded.validate({"p": bad})

    relation_cases = (
        (ParameterRelation.LESS_THAN, 1, 2, True),
        (ParameterRelation.LESS_THAN_OR_EQUAL, 2, 2, True),
        (ParameterRelation.GREATER_THAN, 3, 2, True),
        (ParameterRelation.GREATER_THAN_OR_EQUAL, 2, 2, True),
        (ParameterRelation.NOT_EQUAL, 2, 3, True),
    )
    for relation, left, right, expected in relation_cases:
        schema = FeatureParameterSchema(
            (ParameterField("left", ParameterType.INTEGER, left),),
            (ParameterConstraint("left", relation, right),),
        )
        assert bool(schema.validate()) is expected
    with pytest.raises(ValueError, match="constraint references"):
        FeatureParameterSchema(
            (), (ParameterConstraint("missing", ParameterRelation.NOT_EQUAL, 0),)
        ).validate()


def test_feature_result_accepts_each_declared_value_type() -> None:
    result = _feature_result()
    assert replace(result, value_type=FeatureValueType.INTEGER, value=1).value == 1
    assert replace(result, value_type=FeatureValueType.BOOLEAN, value=True).value is True
    assert replace(result, value_type=FeatureValueType.CATEGORICAL, value="UP").value == "UP"


def test_feature_event_payload_rejects_invalid_identity_availability_and_digest() -> None:
    with pytest.raises(ValueError):
        FeatureUpdatedPayload(
            "",
            FeatureId("f.x"),
            "1.0.0",
            InstrumentId("BTCUSDT"),
            TimestampNs(DAY_NS),
            TimestampNs(DAY_NS + 1),
            FeatureValidityStatus.VALID,
            "a" * 64,
            EventId("parent"),
        )
    with pytest.raises(ValueError):
        FeatureUpdatedPayload(
            "result",
            FeatureId("f.x"),
            " ",
            InstrumentId("BTCUSDT"),
            TimestampNs(DAY_NS),
            TimestampNs(DAY_NS + 1),
            FeatureValidityStatus.VALID,
            "a" * 64,
            EventId("parent"),
        )
    with pytest.raises(ValueError):
        FeatureUpdatedPayload(
            "result",
            FeatureId("f.x"),
            "1.0.0",
            InstrumentId("BTCUSDT"),
            TimestampNs(DAY_NS),
            TimestampNs(DAY_NS - 1),
            FeatureValidityStatus.VALID,
            "a" * 64,
            EventId("parent"),
        )
    with pytest.raises(ValueError):
        FeatureUpdatedPayload(
            "result",
            FeatureId("f.x"),
            "1.0.0",
            InstrumentId("BTCUSDT"),
            TimestampNs(DAY_NS),
            TimestampNs(DAY_NS + 1),
            FeatureValidityStatus.VALID,
            "z" * 64,
            EventId("parent"),
        )


def test_feature_orchestrator_rejects_nonmonotonic_and_invalid_feature_implementations() -> None:
    registry = FeatureRegistry()
    register(registry, DummyFeature("f.monotonic"))
    engine = FeatureOrchestrator(registry)
    first = make_observation(event="mono-1")
    engine.process(first, computed_at_ns=first.context.available_at_ns)
    repeated = make_observation(event="mono-2")
    with pytest.raises(ValueError, match="strictly increasing"):
        engine.process(repeated, computed_at_ns=repeated.context.available_at_ns)

    class BadInitialization(DummyFeature):
        def initialize(self, observation):
            return None

    bad_init_registry = FeatureRegistry()
    register(bad_init_registry, BadInitialization("f.bad-init", stateful=True))
    with pytest.raises(ValueError, match="initialization"):
        FeatureOrchestrator(bad_init_registry).process(
            first, computed_at_ns=first.context.available_at_ns
        )

    class StatelessWithState(DummyFeature):
        def update(self, observation, dependencies, state):
            return FeatureComputation(
                1.0,
                FeatureValidity(FeatureValidityStatus.VALID),
                1,
                1,
                1,
                CounterState(1),
            )

    bad_state_registry = FeatureRegistry()
    register(bad_state_registry, StatelessWithState("f.bad-state"))
    with pytest.raises(ValueError, match="stateless"):
        FeatureOrchestrator(bad_state_registry).process(
            first, computed_at_ns=first.context.available_at_ns
        )

    class ValidWithoutValue(DummyFeature):
        def update(self, observation, dependencies, state):
            return FeatureComputation(
                None, FeatureValidity(FeatureValidityStatus.VALID), 1, 1, 1, None
            )

    bad_value_registry = FeatureRegistry()
    register(bad_value_registry, ValidWithoutValue("f.no-value"))
    with pytest.raises(ValueError, match="no value"):
        FeatureOrchestrator(bad_value_registry).process(
            first, computed_at_ns=first.context.available_at_ns
        )


def test_feature_registry_rejects_missing_implementation_or_reference_identity() -> None:
    class NoReference(DummyFeature):
        reference_id = ""

    registry = FeatureRegistry()
    with pytest.raises(ValueError, match="reference"):
        register(registry, NoReference("f.no-reference"))


def test_feature_metadata_rejects_negative_counts_duplicate_fields_and_missing_contracts() -> None:
    metadata = DummyFeature("f.metadata").metadata
    for changes in (
        {"lookback_count": -1},
        {"warmup_count": -1},
        {"required_market_fields": ("close", "close")},
        {"required_market_fields": ("unrecognized",)},
        {"description": ""},
        {"output_unit": ""},
        {"numerical_dtype": "float32"},
        {"formula_reference": ""},
    ):
        with pytest.raises(ValueError):
            replace(metadata, **changes)


def test_lineage_rejects_each_missing_identity_component() -> None:
    for changes in (
        {"source_event_id": ""},
        {"dataset_id": ""},
        {"dataset_revision_id": ""},
        {"source_record_id": ""},
    ):
        values = {
            "source_event_id": "event",
            "dataset_id": "dataset",
            "dataset_revision_id": "revision",
            "source_record_id": "record",
            "dependency_result_ids": (),
        }
        values.update(changes)
        with pytest.raises(ValueError):
            FeatureLineage(**values)


def test_empty_dependency_graph_and_non_daily_window_are_handled_explicitly() -> None:
    assert FeatureDependencyGraph(()).ordered == ()
    registry = FeatureRegistry()
    register(registry, DummyFeature("f.daily-only"))
    observation = make_observation()
    observation = replace(
        observation,
        bar=replace(observation.bar, interval="1h"),
        context=replace(observation.context, interval="1h"),
    )
    with pytest.raises(ValueError, match="daily bars"):
        FeatureOrchestrator(registry).process(
            observation, computed_at_ns=observation.context.available_at_ns
        )


def test_feature_orchestrator_empty_registry_returns_empty_batch() -> None:
    observation = make_observation()
    batch = FeatureOrchestrator(FeatureRegistry()).process(
        observation, computed_at_ns=observation.context.available_at_ns
    )
    assert batch.results == ()


def test_parameter_allowed_values_and_cross_parameter_failure_are_enforced() -> None:
    schema = FeatureParameterSchema(
        (
            ParameterField(
                "p", ParameterType.INTEGER, 2, minimum=1, maximum=3, allowed_values=(1, 2)
            ),
        )
    )
    with pytest.raises(ValueError, match="allowed"):
        schema.validate({"p": 3})
    for relation in ParameterRelation:
        schema = FeatureParameterSchema(
            (ParameterField("p", ParameterType.INTEGER, 1),),
            (ParameterConstraint("p", relation, 1),),
        )
        if relation in (
            ParameterRelation.NOT_EQUAL,
            ParameterRelation.LESS_THAN,
            ParameterRelation.GREATER_THAN,
        ):
            with pytest.raises(ValueError):
                schema.validate()
        else:
            assert schema.validate()["p"] == 1


def test_feature_state_snapshot_and_metadata_require_complete_contracts() -> None:
    with pytest.raises(ValueError, match="schema"):
        FeatureStateSnapshot(2, (), ())
    with pytest.raises(ValueError, match="finite"):
        FeatureStateSnapshot(1, (), (("variance", float("nan")),))
    metadata = DummyFeature("f.complete").metadata
    for field in (
        "feature_version",
        "feature_name",
        "description",
        "output_unit",
        "frequency",
        "numerical_dtype",
        "numerical_tolerance_profile",
        "implementation_reference",
        "formula_reference",
    ):
        with pytest.raises(ValueError):
            replace(metadata, **{field: ""})


def test_registry_rejects_non_metadata_feature_definition() -> None:
    class WrongMetadata:
        metadata = object()
        implementation_version = "1.0"
        reference_id = "reference"

    with pytest.raises(TypeError, match="FeatureMetadata"):
        FeatureRegistry().register(WrongMetadata(), FeatureParameterSchema())


def test_feature_snapshot_scalar_state_must_have_unique_keys() -> None:
    registry = FeatureRegistry()
    register(registry, DummyFeature("f.scalar", stateful=True))
    engine = FeatureOrchestrator(registry)
    observation = make_observation()
    engine.process(observation, computed_at_ns=observation.context.available_at_ns)
    snapshot = engine.snapshot(engine.state_keys[0])
    with pytest.raises(ValueError):
        replace(snapshot, scalar_state=(("count", 1), ("count", 2)))


def test_feature_batch_publisher_emits_typed_updates_and_invalidations() -> None:
    parent_timestamp = TimestampNs(DAY_NS + 1)
    parent = EventEnvelope(
        EventId("publisher-parent"),
        EventType.BAR_CLOSE,
        SourceId("binance"),
        parent_timestamp,
        3,
        SystemPayload("source"),
        available_at_ns=parent_timestamp,
        barrier_ts_ns=parent_timestamp,
    )
    valid_registry = FeatureRegistry()
    register(valid_registry, DummyFeature("f.publish-valid"))
    valid_observation = make_observation(event="publisher-valid")
    valid_batch = FeatureOrchestrator(valid_registry).process(
        valid_observation, computed_at_ns=valid_observation.context.available_at_ns
    )
    valid_parent = replace(
        parent,
        event_id=valid_observation.context.event_id,
        correlation_id=valid_observation.context.event_id,
    )
    emitted: list[EventEnvelope] = []
    events = publish_feature_batch(
        valid_batch,
        parent_event=valid_parent,
        computed_at_ns=valid_observation.context.available_at_ns,
        publish=emitted.append,
    )
    assert len(events) == 1
    assert events[0].event_type is EventType.FEATURE_UPDATED
    assert emitted == list(events)

    invalid_registry = FeatureRegistry()
    register(invalid_registry, DummyFeature("f.publish-invalid", valid=False))
    invalid_observation = make_observation(event="publisher-invalid")
    invalid_batch = FeatureOrchestrator(invalid_registry).process(
        invalid_observation, computed_at_ns=invalid_observation.context.available_at_ns
    )
    invalid_parent = replace(
        parent,
        event_id=invalid_observation.context.event_id,
        correlation_id=invalid_observation.context.event_id,
    )
    invalid_events = publish_feature_batch(
        invalid_batch,
        parent_event=invalid_parent,
        computed_at_ns=invalid_observation.context.available_at_ns,
        publish=lambda event: None,
    )
    assert [event.event_type for event in invalid_events] == [
        EventType.FEATURE_UPDATED,
        EventType.FEATURE_INVALIDATED,
    ]
    with pytest.raises(ValueError, match="parent event"):
        publish_feature_batch(
            FeatureBatch(EventId("different"), ()),
            parent_event=parent,
            computed_at_ns=parent_timestamp,
            publish=lambda event: None,
        )


def test_feature_orchestrator_requires_strict_point_in_time_context() -> None:
    registry = FeatureRegistry()
    register(registry, DummyFeature("f.pit"))
    observation = make_observation()
    observation = replace(observation, context=replace(observation.context, strict_pit_mode=False))
    with pytest.raises(ValueError, match="strict point-in-time"):
        FeatureOrchestrator(registry).process(
            observation, computed_at_ns=observation.context.available_at_ns
        )


class FakeDatasetManifest:
    def __init__(self, bar: DailyBar) -> None:
        self.dataset_id = DatasetId("daily-bars")
        self.dataset_revision_id = DatasetRevisionId("revision-a")
        self.dataset_status = DatasetStatus.FROZEN
        self.instrument_ids = (bar.instrument_id,)
        self.venue_id = bar.venue_id
        self.interval = bar.interval
        self.revision_available_at_ns = TimestampNs(bar.available_at_ns.value + 1)


class FakeMarketDataQuery:
    def __init__(self, bar: DailyBar) -> None:
        self.bar = bar
        self.queries: list[DatasetQuery] = []

    def manifest(self, query: DatasetQuery):
        self.queries.append(query)
        return FakeDatasetManifest(self.bar)

    def snapshot(self, query: DatasetQuery):
        self.queries.append(query)
        return (self.bar,)


def make_bar_close_event(observation: FeatureObservation) -> EventEnvelope:
    bar = observation.bar
    source_record_id = observation.source_record_id
    event_id = market_data_event_id(
        source_id=bar.source_id,
        instrument_id=bar.instrument_id,
        interval=bar.interval.value,
        source_record_id=source_record_id,
        source_revision_id=bar.revision_id,
    )
    payload = MarketDataReferencePayload(
        observation.context.dataset_id,
        observation.context.dataset_revision_id,
        bar.instrument_id,
        bar.source_id,
        source_record_id,
        bar.revision_id,
        EventType.BAR_CLOSE.value,
        bar.bar_start_ns,
        bar.bar_end_ns,
    )
    return EventEnvelope(
        event_id,
        EventType.BAR_CLOSE,
        bar.source_id,
        bar.available_at_ns,
        3,
        payload,
        exchange_ts_ns=bar.bar_end_ns,
        available_at_ns=bar.available_at_ns,
        barrier_ts_ns=bar.available_at_ns,
        idempotency_key=f"event:{event_id}",
        correlation_id=event_id,
        producer_category="market-data",
        ingest_sequence=0,
    )


def test_stage4_bar_close_handler_resolves_pit_bar_and_emits_feature_event() -> None:
    observation = make_observation(event="bar-close-handler")
    event = make_bar_close_event(observation)
    query = FakeMarketDataQuery(observation.bar)
    registry = FeatureRegistry()
    register(registry, DummyFeature("f.event-handler"))
    handler = FeatureBarCloseHandler(
        PinnedRevisionBarResolver(query),
        FeatureOrchestrator(registry),
        run_id=observation.context.run_id,
        configuration_hash=observation.context.configuration_hash,
        numerical_policy_version=observation.context.numerical_policy_version,
    )
    bus = EventBus(build_stage5_event_registry())
    bus.register_handler(handler.registration())
    result = bus.dispatch(event)
    assert len(query.queries) == 2
    assert result.handler_results[0].derived_events[0].event_type is EventType.FEATURE_UPDATED


def test_pinned_revision_resolver_fails_closed_on_missing_or_wrong_records() -> None:
    observation = make_observation(event="bar-close-missing")
    event = make_bar_close_event(observation)

    class EmptyQuery(FakeMarketDataQuery):
        def snapshot(self, query):
            return ()

    with pytest.raises(LookupError, match="exactly one"):
        PinnedRevisionBarResolver(EmptyQuery(observation.bar)).resolve(event)

    wrong_event = replace(event, event_type=EventType.BAR_OPEN)
    with pytest.raises(ValueError, match="BAR_CLOSE"):
        PinnedRevisionBarResolver(FakeMarketDataQuery(observation.bar)).resolve(wrong_event)

    class DraftQuery(FakeMarketDataQuery):
        def manifest(self, query):
            manifest = FakeDatasetManifest(self.bar)
            manifest.dataset_status = DatasetStatus.DRAFT
            return manifest

    with pytest.raises(ValueError, match="validated or frozen"):
        PinnedRevisionBarResolver(DraftQuery(observation.bar)).resolve(event)


def test_future_observation_perturbation_cannot_change_prior_feature_result() -> None:
    registry = FeatureRegistry()
    register(registry, DummyFeature("f.causal"))
    day_one = make_observation(day=1, event="causal-day-1")
    baseline_engine = FeatureOrchestrator(registry)
    baseline = baseline_engine.process(
        day_one, computed_at_ns=day_one.context.available_at_ns
    ).results[0]

    perturbed_engine = FeatureOrchestrator(registry)
    prior = perturbed_engine.process(
        day_one, computed_at_ns=day_one.context.available_at_ns
    ).results[0]
    future = make_observation(day=2, event="causal-day-2")
    future = replace(
        future,
        bar=replace(
            future.bar,
            close=Price(Decimal("999")),
            high=Price(Decimal("1000")),
        ),
        source_record_id="future-record-revised",
    )
    perturbed_engine.process(future, computed_at_ns=future.context.available_at_ns)
    assert prior == baseline


def test_feature_event_failure_rolls_back_all_state_before_retry() -> None:
    class FailOnceFeature(DummyFeature):
        def __init__(self, feature_id: str) -> None:
            super().__init__(feature_id)
            self.fail_next = True

        def update(self, observation, dependencies, state):
            if self.fail_next:
                self.fail_next = False
                raise RuntimeError("transient feature failure")
            return super().update(observation, dependencies, state)

    registry = FeatureRegistry()
    register(registry, DummyFeature("f.a-counter", stateful=True))
    register(registry, FailOnceFeature("f.z-fail-once"))
    engine = FeatureOrchestrator(registry)
    observation = make_observation(event="atomic-feature-event")
    with pytest.raises(RuntimeError, match="transient"):
        engine.process(observation, computed_at_ns=observation.context.available_at_ns)
    assert engine.state_keys == ()
    assert engine._last_observation == {}
    assert engine._last_event_ids == {}
    assert engine._last_validity == {}

    batch = engine.process(observation, computed_at_ns=observation.context.available_at_ns)
    assert len(batch.results) == 2
    key = engine.state_keys[0]
    snapshot = engine.snapshot(key)
    assert dict(snapshot.scalar_state)["count"] == 1
    assert engine.process(observation, computed_at_ns=observation.context.available_at_ns) == batch
    assert dict(engine.snapshot(key).scalar_state)["count"] == 1


def test_pinned_resolver_rejects_wrong_payload_and_incomplete_bar_reference() -> None:
    observation = make_observation(event="resolver-invalid-payload")
    event = make_bar_close_event(observation)
    resolver = PinnedRevisionBarResolver(FakeMarketDataQuery(observation.bar))
    with pytest.raises(TypeError, match="MarketDataReferencePayload"):
        resolver.resolve(replace(event, payload=SystemPayload("not-market-data")))
    with pytest.raises(ValueError, match="completed interval"):
        resolver.resolve(replace(event, payload=replace(event.payload, valid_to_ns=None)))


def test_pinned_resolver_rejects_missing_logical_timestamps() -> None:
    observation = make_observation(event="resolver-missing-time")
    event = make_bar_close_event(observation)
    with pytest.raises(ValueError, match="availability and barrier"):
        PinnedRevisionBarResolver(FakeMarketDataQuery(observation.bar)).resolve(
            replace(event, available_at_ns=None)
        )


def test_pinned_resolver_rejects_manifest_and_event_identity_mismatches() -> None:
    observation = make_observation(event="resolver-identity")
    event = make_bar_close_event(observation)

    class WrongRevisionQuery(FakeMarketDataQuery):
        def manifest(self, query):
            manifest = FakeDatasetManifest(self.bar)
            manifest.dataset_revision_id = DatasetRevisionId("wrong-revision")
            return manifest

    with pytest.raises(ValueError, match="manifest identity"):
        PinnedRevisionBarResolver(WrongRevisionQuery(observation.bar)).resolve(event)
    with pytest.raises(ValueError, match="event identity"):
        PinnedRevisionBarResolver(FakeMarketDataQuery(observation.bar)).resolve(
            replace(event, event_id=EventId("wrong-event-id"))
        )


def test_pinned_resolver_rejects_unknown_instrument_and_non_daily_dataset() -> None:
    observation = make_observation(event="resolver-universe")
    event = make_bar_close_event(observation)

    class MissingInstrumentQuery(FakeMarketDataQuery):
        def manifest(self, query):
            manifest = FakeDatasetManifest(self.bar)
            manifest.instrument_ids = (InstrumentId("ETHUSDT"),)
            return manifest

    with pytest.raises(ValueError, match="absent from"):
        PinnedRevisionBarResolver(MissingInstrumentQuery(observation.bar)).resolve(event)

    class IntradayManifest(FakeMarketDataQuery):
        def manifest(self, query):
            manifest = FakeDatasetManifest(self.bar)
            manifest.interval = "1h"
            return manifest

    with pytest.raises(ValueError, match="daily bars only"):
        PinnedRevisionBarResolver(IntradayManifest(observation.bar)).resolve(event)


def test_pinned_resolver_rejects_bar_venue_and_barrier_mismatch() -> None:
    observation = make_observation(event="resolver-bar-contract")
    event = make_bar_close_event(observation)
    wrong_venue_bar = replace(observation.bar, venue_id=VenueId("other_venue"))

    class WrongVenueBarQuery(FakeMarketDataQuery):
        def manifest(self, query):
            manifest = FakeDatasetManifest(self.bar)
            manifest.venue_id = VenueId("binance_spot")
            return manifest

    with pytest.raises(ValueError, match="venue or interval"):
        PinnedRevisionBarResolver(WrongVenueBarQuery(wrong_venue_bar)).resolve(event)
    with pytest.raises(ValueError, match="barrier cannot precede"):
        PinnedRevisionBarResolver(FakeMarketDataQuery(observation.bar)).resolve(
            replace(event, barrier_ts_ns=TimestampNs(observation.bar.available_at_ns.value - 1))
        )


def test_feature_handler_rejects_invalid_configuration_and_empty_policy() -> None:
    observation = make_observation(event="handler-config")
    query = FakeMarketDataQuery(observation.bar)
    registry = FeatureRegistry()
    register(registry, DummyFeature("f.handler-config"))
    resolver = PinnedRevisionBarResolver(query)
    with pytest.raises(ValueError, match="configuration_hash"):
        FeatureBarCloseHandler(
            resolver,
            FeatureOrchestrator(registry),
            run_id=observation.context.run_id,
            configuration_hash="bad",
            numerical_policy_version="numeric-v1",
        )
    with pytest.raises(ValueError, match="numerical_policy_version"):
        FeatureBarCloseHandler(
            resolver,
            FeatureOrchestrator(registry),
            run_id=observation.context.run_id,
            configuration_hash="a" * 64,
            numerical_policy_version=" ",
        )


def test_feature_lineage_validates_all_source_and_dependency_ids() -> None:
    with pytest.raises(ValueError, match="source_event_id"):
        FeatureLineage("", "dataset", "revision", "record", ())
    with pytest.raises(ValueError, match="input record IDs must be unique"):
        FeatureLineage("event", "dataset", "revision", "record", (), ("record", "record"))
    with pytest.raises(ValueError, match="current source record must be last"):
        FeatureLineage("event", "dataset", "revision", "record", (), ("record", "later"))
    with pytest.raises(ValueError, match="dependency result IDs must be unique"):
        FeatureLineage("event", "dataset", "revision", "record", ("dep", "dep"))
    with pytest.raises(ValueError, match="dependency result IDs must be nonempty"):
        FeatureLineage("event", "dataset", "revision", "record", ("",))
    lineage = FeatureLineage("event", "dataset", "revision", "record", (), ("prior", "record"))
    assert (
        lineage.digest
        == FeatureLineage("event", "dataset", "revision", "record", (), ("prior", "record")).digest
    )


def test_orchestrator_rejects_stateless_feature_initializing_state() -> None:
    class BadStatelessFeature(DummyFeature):
        def initialize(self, observation):
            return CounterState(0)

    registry = FeatureRegistry()
    register(registry, BadStatelessFeature("f.bad-stateless"))
    engine = FeatureOrchestrator(registry)
    item = make_observation()
    with pytest.raises(ValueError, match="stateless feature initialization"):
        engine.process(item, computed_at_ns=item.context.available_at_ns)


def test_orchestrator_rejects_stateful_feature_losing_state_after_gap() -> None:
    class LoseStateAfterGap(DummyFeature):
        def __init__(self):
            super().__init__("f.lose-state", stateful=True)
            self.updates = 0

        def update(self, observation, dependencies, state):
            self.updates += 1
            if self.updates == 2:
                return FeatureComputation(
                    None,
                    FeatureValidity(
                        FeatureValidityStatus.WARMING_UP,
                        "RESET",
                        "state reset test",
                    ),
                    0,
                    1,
                    0,
                    None,
                )
            return super().update(observation, dependencies, state)

    registry = FeatureRegistry()
    register(registry, LoseStateAfterGap())
    engine = FeatureOrchestrator(registry)
    first = make_observation(day=1, event="lose-state-1")
    engine.process(first, computed_at_ns=first.context.available_at_ns)
    gap = make_observation(day=3, event="lose-state-3")
    with pytest.raises(ValueError, match="after a gap"):
        engine.process(gap, computed_at_ns=gap.context.available_at_ns)


def test_orchestrator_rejects_stateless_feature_returning_state_after_gap() -> None:
    class BadStatelessGapFeature(DummyFeature):
        def __init__(self):
            super().__init__("f.bad-stateless-gap")
            self.initializations = 0

        def initialize(self, observation):
            self.initializations += 1
            return None if self.initializations == 1 else CounterState(0)

        def update(self, observation, dependencies, state):
            return FeatureComputation(
                1.0,
                FeatureValidity(FeatureValidityStatus.VALID),
                1,
                1,
                1,
                None,
            )

    registry = FeatureRegistry()
    register(registry, BadStatelessGapFeature())
    engine = FeatureOrchestrator(registry)
    first = make_observation(day=1, event="bad-stateless-gap-1")
    engine.process(first, computed_at_ns=first.context.available_at_ns)
    gap = make_observation(day=3, event="bad-stateless-gap-3")
    with pytest.raises(ValueError, match="stateless feature initialization"):
        engine.process(gap, computed_at_ns=gap.context.available_at_ns)


def test_orchestrator_rejects_feature_computation_availability_regression() -> None:
    class EarlyAvailabilityFeature(DummyFeature):
        def update(self, observation, dependencies, state):
            result = super().update(observation, dependencies, state)
            return replace(
                result,
                available_at_ns=TimestampNs(observation.context.available_at_ns.value - 1),
            )

    registry = FeatureRegistry()
    register(registry, EarlyAvailabilityFeature("f.early-availability"))
    engine = FeatureOrchestrator(registry)
    item = make_observation()
    with pytest.raises(ValueError, match="precedes a declared input availability"):
        engine.process(item, computed_at_ns=TimestampNs(item.context.available_at_ns.value + 1))


def test_orchestrator_rejects_computation_before_declared_feature_availability() -> None:
    class LateAvailabilityFeature(DummyFeature):
        def update(self, observation, dependencies, state):
            result = super().update(observation, dependencies, state)
            return replace(
                result,
                available_at_ns=TimestampNs(observation.context.available_at_ns.value + 10),
            )

    registry = FeatureRegistry()
    register(registry, LateAvailabilityFeature("f.late-availability"))
    engine = FeatureOrchestrator(registry)
    item = make_observation()
    with pytest.raises(ValueError, match="computation timestamp precedes"):
        engine.process(item, computed_at_ns=item.context.available_at_ns)


def test_orchestrator_rejects_invalid_feature_value_substitution() -> None:
    class InvalidWithValue(DummyFeature):
        def update(self, observation, dependencies, state):
            return FeatureComputation(
                0.0,
                FeatureValidity(
                    FeatureValidityStatus.INVALID_INPUT,
                    "INVALID",
                    "invalid output must not carry a value",
                ),
                1,
                1,
                0,
                None,
            )

    registry = FeatureRegistry()
    register(registry, InvalidWithValue("f.invalid-with-value"))
    engine = FeatureOrchestrator(registry)
    item = make_observation()
    with pytest.raises(ValueError, match="substitute value"):
        engine.process(item, computed_at_ns=item.context.available_at_ns)


def test_stateless_feature_cache_hit_reuses_identical_result_across_orchestrators() -> None:
    class CountingFeature(DummyFeature):
        def __init__(self):
            super().__init__("f.cache-reuse")
            self.calls = 0

        def update(self, observation, dependencies, state):
            self.calls += 1
            return super().update(observation, dependencies, state)

    registry = FeatureRegistry()
    feature = CountingFeature()
    register(registry, feature)
    cache = FeatureCache()
    item = make_observation(event="cache-reuse-event")
    first = FeatureOrchestrator(registry, cache)
    expected = first.process(item, computed_at_ns=item.context.available_at_ns)
    second = FeatureOrchestrator(registry, cache)
    actual = second.process(item, computed_at_ns=item.context.available_at_ns)
    assert actual == expected
    assert feature.calls == 1


def test_orchestrator_rejects_stateful_gap_initialization_without_state() -> None:
    class MissingResetState(DummyFeature):
        def __init__(self):
            super().__init__("f.missing-reset-state", stateful=True)
            self.initializations = 0

        def initialize(self, observation):
            self.initializations += 1
            return CounterState(0) if self.initializations == 1 else None

    registry = FeatureRegistry()
    register(registry, MissingResetState())
    engine = FeatureOrchestrator(registry)
    first = make_observation(day=1, event="missing-reset-state-1")
    engine.process(first, computed_at_ns=first.context.available_at_ns)
    gap = make_observation(day=3, event="missing-reset-state-3")
    with pytest.raises(ValueError, match="stateful feature initialization"):
        engine.process(gap, computed_at_ns=gap.context.available_at_ns)


@pytest.mark.parametrize("availability_offset", [-1, 1])
def test_orchestrator_validates_gap_feature_availability(availability_offset) -> None:
    class DelayedGapFeature(DummyFeature):
        def __init__(self):
            super().__init__("f.delayed-gap", stateful=True)
            self.updates = 0

        def update(self, observation, dependencies, state):
            self.updates += 1
            if self.updates == 1:
                return super().update(observation, dependencies, state)
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.WARMING_UP,
                    "RESET",
                    "reset after daily gap",
                ),
                1,
                2,
                1,
                CounterState(1),
                available_at_ns=TimestampNs(
                    observation.context.available_at_ns.value + availability_offset
                ),
            )

    registry = FeatureRegistry()
    register(registry, DelayedGapFeature())
    engine = FeatureOrchestrator(registry)
    first = make_observation(day=1, event=f"delayed-gap-{availability_offset}-1")
    engine.process(first, computed_at_ns=first.context.available_at_ns)
    gap = make_observation(day=3, event=f"delayed-gap-{availability_offset}-3")
    if availability_offset < 0:
        with pytest.raises(ValueError, match="precedes a declared input availability"):
            engine.process(
                gap,
                computed_at_ns=TimestampNs(gap.context.available_at_ns.value + 10),
            )
    else:
        with pytest.raises(ValueError, match="computation timestamp precedes"):
            engine.process(gap, computed_at_ns=gap.context.available_at_ns)


def test_feature_handler_revalidates_payload_and_logical_timestamps_after_resolution() -> None:
    observation = make_observation(event="handler-payload-revalidation")
    event = make_bar_close_event(observation)

    class StaticResolver:
        def resolve(self, event):
            return observation.bar

    registry = FeatureRegistry()
    register(registry, DummyFeature("f.handler-revalidation"))
    handler = FeatureBarCloseHandler(
        StaticResolver(),
        FeatureOrchestrator(registry),
        run_id=observation.context.run_id,
        configuration_hash=observation.context.configuration_hash,
        numerical_policy_version=observation.context.numerical_policy_version,
    )
    with pytest.raises(TypeError, match="MarketDataReferencePayload"):
        handler(replace(event, payload=SystemPayload("wrong-payload")))
    with pytest.raises(ValueError, match="availability and barrier"):
        handler(replace(event, available_at_ns=None))


def test_orchestrator_propagates_dependency_warmup_without_flattening_to_invalid() -> None:
    class WarmupFeature(DummyFeature):
        def update(self, observation, dependencies, state):
            return FeatureComputation(
                None,
                FeatureValidity(
                    FeatureValidityStatus.WARMING_UP,
                    "UPSTREAM_WARMUP",
                    "upstream rolling window is not complete",
                ),
                1,
                5,
                1,
                None,
            )

    upstream = WarmupFeature("f.upstream-warmup")
    downstream = DummyFeature("f.downstream-warmup")
    downstream.metadata = replace(
        downstream.metadata,
        dependencies=(FeatureDependency(FeatureId("f.upstream-warmup"), "1.0.0"),),
    )
    registry = FeatureRegistry()
    register(registry, upstream)
    register(registry, downstream)
    item = make_observation(event="dependency-warmup")
    results = (
        FeatureOrchestrator(registry)
        .process(item, computed_at_ns=item.context.available_at_ns)
        .results
    )
    downstream_result = next(
        item for item in results if item.feature_id == FeatureId("f.downstream-warmup")
    )
    assert downstream_result.validity.status is FeatureValidityStatus.WARMING_UP
    assert downstream_result.value is None
