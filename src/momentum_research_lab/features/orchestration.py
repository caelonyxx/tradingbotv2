"""Deterministic, serial feature execution over completed canonical bars."""

from dataclasses import dataclass, replace
from hashlib import sha256

from momentum_research_lab.domain.enums import MarketDataInterval
from momentum_research_lab.domain.identifiers import EventId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.features.base import FeatureComputation, FeatureState
from momentum_research_lab.features.cache import FeatureCache, FeatureCacheKey
from momentum_research_lab.features.dependency_graph import FeatureDependencyGraph
from momentum_research_lab.features.execution_context import FeatureObservation
from momentum_research_lab.features.identifiers import FeatureId
from momentum_research_lab.features.lineage import FeatureLineage
from momentum_research_lab.features.metadata import WindowSemantics
from momentum_research_lab.features.registry import FeatureRegistration, FeatureRegistry
from momentum_research_lab.features.results import FeatureResult
from momentum_research_lab.features.snapshots import FeatureSnapshot
from momentum_research_lab.features.validity import FeatureValidity, FeatureValidityStatus
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes

_DAY_NS = 86_400_000_000_000


@dataclass(frozen=True, slots=True)
class FeatureStateKey:
    feature_id: str
    feature_version: str
    parameter_hash: str
    instrument_id: str
    dataset_revision_id: str


@dataclass(frozen=True, slots=True)
class FeatureStateCompatibility:
    implementation_version: str
    configuration_hash: str
    numerical_policy_version: str


@dataclass(frozen=True, slots=True)
class FeatureBatch:
    event_id: EventId
    results: tuple[FeatureResult, ...]


class FeatureOrchestrator:
    """Single-owner orchestrator; state is partitioned by feature/instrument/revision."""

    def __init__(self, registry: FeatureRegistry, cache: FeatureCache | None = None) -> None:
        self.registry = registry
        self.cache = cache if cache is not None else FeatureCache()
        self._states: dict[FeatureStateKey, FeatureState] = {}
        self._processed: dict[EventId, tuple[str, FeatureBatch]] = {}
        self._last_observation: dict[FeatureStateKey, int] = {}
        self._last_event_ids: dict[FeatureStateKey, str] = {}
        self._last_validity: dict[FeatureStateKey, FeatureValidityStatus] = {}
        self._state_compatibility: dict[FeatureStateKey, FeatureStateCompatibility] = {}
        self._graph = FeatureDependencyGraph(self.registry.all())

    def process(
        self, observation: FeatureObservation, *, computed_at_ns: TimestampNs
    ) -> FeatureBatch:
        if not observation.context.strict_pit_mode:
            raise ValueError("Stage 5 feature execution requires strict point-in-time mode")
        event_id = observation.context.event_id
        event_digest = sha256(canonical_json_bytes(observation)).hexdigest()
        prior = self._processed.get(event_id)
        if prior is not None:
            if prior[0] != event_digest:
                raise ValueError("event ID was reused with different feature input content")
            return prior[1]

        instrument_key = str(observation.context.instrument_id)
        revision_key = str(observation.context.dataset_revision_id)
        scoped_registrations = {
            FeatureStateKey(
                str(registration.metadata.feature_id),
                registration.metadata.feature_version,
                registration.parameter_hash,
                instrument_key,
                revision_key,
            ): registration
            for registration in self._graph.ordered
        }
        state_backup = {
            key: (scoped_registrations[key].feature, self._states[key].snapshot())
            for key in scoped_registrations
            if key in self._states
        }
        last_observation_backup = {
            key: self._last_observation[key]
            for key in scoped_registrations
            if key in self._last_observation
        }
        last_event_backup = {
            key: self._last_event_ids[key]
            for key in scoped_registrations
            if key in self._last_event_ids
        }
        last_validity_backup = {
            key: self._last_validity[key]
            for key in scoped_registrations
            if key in self._last_validity
        }
        compatibility_backup = {
            key: self._state_compatibility[key]
            for key in scoped_registrations
            if key in self._state_compatibility
        }
        results_by_key: dict[tuple[str, str], FeatureResult] = {}
        output: list[FeatureResult] = []
        try:
            for registration in self._graph.ordered:
                result = self._process_registration(
                    registration, observation, computed_at_ns, results_by_key
                )
                results_by_key[(str(result.feature_id), result.feature_version)] = result
                output.append(result)
        except Exception:
            for key in scoped_registrations:
                self._states.pop(key, None)
                self._last_observation.pop(key, None)
                self._last_event_ids.pop(key, None)
                self._last_validity.pop(key, None)
                self._state_compatibility.pop(key, None)
            self._states.update(
                {
                    key: feature.restore_state(snapshot)
                    for key, (feature, snapshot) in state_backup.items()
                }
            )
            self._last_observation.update(last_observation_backup)
            self._last_event_ids.update(last_event_backup)
            self._last_validity.update(last_validity_backup)
            self._state_compatibility.update(compatibility_backup)
            raise
        batch = FeatureBatch(event_id, tuple(output))
        self._processed[event_id] = (event_digest, batch)
        return batch

    def _process_registration(
        self,
        registration: FeatureRegistration,
        observation: FeatureObservation,
        computed_at_ns: TimestampNs,
        prior_results: dict[tuple[str, str], FeatureResult],
    ) -> FeatureResult:
        metadata = registration.metadata
        context = replace(
            observation.context,
            feature_version=registration.feature_version,
            parameter_hash=registration.parameter_hash,
        )
        feature_observation = replace(observation, context=context)
        dependencies = tuple(
            prior_results[(str(item.feature_id), item.feature_version)]
            for item in metadata.dependencies
        )
        availability = max(
            [context.available_at_ns.value, *(item.available_at_ns.value for item in dependencies)]
        )
        if computed_at_ns.value < availability:
            raise ValueError("feature computation timestamp precedes input availability")
        state_key = FeatureStateKey(
            str(metadata.feature_id),
            metadata.feature_version,
            registration.parameter_hash,
            str(context.instrument_id),
            str(context.dataset_revision_id),
        )
        compatibility = FeatureStateCompatibility(
            registration.feature.implementation_version,
            context.configuration_hash,
            context.numerical_policy_version,
        )
        if metadata.stateful:
            previous_compatibility = self._state_compatibility.get(state_key)
            if previous_compatibility is not None and previous_compatibility != compatibility:
                raise ValueError("feature state compatibility identity mismatch")
        if self._last_event_ids.get(state_key) == str(context.event_id):
            raise ValueError("duplicate event was already applied to restored feature state")
        previous_ts = self._last_observation.get(state_key)
        if previous_ts is not None and context.observation_ts_ns.value <= previous_ts:
            raise ValueError("feature observations must be strictly increasing per state key")
        if (
            metadata.window_semantics is WindowSemantics.CONSECUTIVE_DAILY_OBSERVATIONS
            and context.interval is not MarketDataInterval.ONE_DAY
        ):
            raise ValueError("contiguous-observation features require daily bars")
        gap_detected = (
            previous_ts is not None
            and metadata.window_semantics is WindowSemantics.CONSECUTIVE_DAILY_OBSERVATIONS
            and context.observation_ts_ns.value - previous_ts != _DAY_NS
        )
        missing_market_fields = tuple(
            field
            for field in metadata.required_market_fields
            if getattr(feature_observation.bar, field) is None
        )
        misaligned_dependencies = any(
            item.instrument_id != context.instrument_id
            or item.observation_ts_ns != context.observation_ts_ns
            or item.dataset_revision_id != context.dataset_revision_id
            or item.dataset_id != context.dataset_id
            or item.venue_id != context.venue_id
            or item.interval != context.interval
            for item in dependencies
        )
        invalid_dependency = next(
            (item for item in dependencies if not item.validity.is_valid), None
        )
        if missing_market_fields:
            self._states.pop(state_key, None)
            self._last_event_ids.pop(state_key, None)
            self._last_validity.pop(state_key, None)
            self._state_compatibility.pop(state_key, None)
            self._last_observation[state_key] = context.observation_ts_ns.value
            computation = FeatureComputation(
                value=None,
                validity=FeatureValidity(
                    FeatureValidityStatus.INVALID_INPUT,
                    "REQUIRED_MARKET_FIELD_MISSING",
                    f"required canonical market fields are missing: {missing_market_fields}",
                ),
                input_count=0,
                warmup_required=metadata.warmup_count,
                warmup_observed=0,
                state=None,
            )
        elif gap_detected:
            self._states.pop(state_key, None)
            self._last_event_ids.pop(state_key, None)
            self._last_validity.pop(state_key, None)
            self._state_compatibility.pop(state_key, None)
            reset_state = registration.feature.initialize(feature_observation)
            if metadata.stateful and reset_state is None:
                raise ValueError("stateful feature initialization must return state after a gap")
            if not metadata.stateful and reset_state is not None:
                raise ValueError("stateless feature initialization must not return state")
            computation = registration.feature.update(
                feature_observation, dependencies, reset_state
            )
            if computation.available_at_ns is not None:
                if computation.available_at_ns.value < availability:
                    raise ValueError("feature availability precedes a declared input availability")
                availability = computation.available_at_ns.value
            if computed_at_ns.value < availability:
                raise ValueError("feature computation timestamp precedes all input availability")
            computation = replace(
                computation,
                value=None,
                exact_sign=None,
                validity=FeatureValidity(
                    FeatureValidityStatus.MISSING_OBSERVATION,
                    "DAILY_GAP",
                    "required consecutive UTC daily observation is missing; state reset and "
                    "current bar begins new warm-up",
                ),
            )
            if metadata.stateful:
                if computation.state is None:
                    raise ValueError("stateful feature update must return state after a gap")
                self._states[state_key] = computation.state
                self._last_event_ids[state_key] = str(context.event_id)
                self._state_compatibility[state_key] = compatibility
            self._last_observation[state_key] = context.observation_ts_ns.value
        elif misaligned_dependencies or invalid_dependency is not None:
            self._states.pop(state_key, None)
            self._last_observation.pop(state_key, None)
            self._last_event_ids.pop(state_key, None)
            self._last_validity.pop(state_key, None)
            self._state_compatibility.pop(state_key, None)
            dependency_status = (
                FeatureValidityStatus.DEPENDENCY_INVALID
                if misaligned_dependencies or invalid_dependency is None
                else invalid_dependency.validity.status
            )
            if dependency_status not in {
                FeatureValidityStatus.WARMING_UP,
                FeatureValidityStatus.MISSING_OBSERVATION,
                FeatureValidityStatus.STALE_INPUT,
                FeatureValidityStatus.NUMERICALLY_UNSTABLE,
            }:
                dependency_status = FeatureValidityStatus.DEPENDENCY_INVALID
            computation = FeatureComputation(
                value=None,
                validity=FeatureValidity(
                    dependency_status,
                    f"DEPENDENCY_{dependency_status.value}",
                    "required feature dependency is invalid or misaligned",
                ),
                input_count=0,
                warmup_required=metadata.warmup_count,
                warmup_observed=0,
                state=None,
            )
        else:
            lineage = FeatureLineage(
                source_event_id=str(context.event_id),
                dataset_id=str(context.dataset_id),
                dataset_revision_id=str(context.dataset_revision_id),
                source_record_id=observation.source_record_id,
                dependency_result_ids=tuple(item.feature_result_id for item in dependencies),
            )
            cache_key = FeatureCacheKey(
                feature_id=metadata.feature_id,
                feature_version=metadata.feature_version,
                parameter_hash=registration.parameter_hash,
                configuration_hash=context.configuration_hash,
                instrument_id=str(context.instrument_id),
                observation_ts_ns=context.observation_ts_ns.value,
                dataset_id=str(context.dataset_id),
                dataset_revision_id=str(context.dataset_revision_id),
                lineage_digest=lineage.digest,
                numerical_policy_version=context.numerical_policy_version,
                implementation_version=registration.feature.implementation_version,
            )
            cached = None if metadata.stateful else self.cache.get(cache_key)
            if cached is not None:
                return cached
            state = self._states.get(state_key)
            if state is None:
                state = registration.feature.initialize(feature_observation)
            if metadata.stateful and state is None:
                raise ValueError("stateful feature initialization must return state")
            if not metadata.stateful and state is not None:
                raise ValueError("stateless feature initialization must not return state")
            computation = registration.feature.update(feature_observation, dependencies, state)
            if computation.available_at_ns is not None:
                if computation.available_at_ns.value < availability:
                    raise ValueError("feature availability precedes a declared input availability")
                availability = computation.available_at_ns.value
            if computed_at_ns.value < availability:
                raise ValueError("feature computation timestamp precedes all input availability")
            if metadata.stateful and computation.state is None:
                raise ValueError("stateful feature computation must return state")
            if not metadata.stateful and computation.state is not None:
                raise ValueError("stateless feature computation must not return state")
            if metadata.stateful and computation.state is not None:
                self._states[state_key] = computation.state
                self._last_event_ids[state_key] = str(context.event_id)
                self._state_compatibility[state_key] = compatibility
            self._last_observation[state_key] = context.observation_ts_ns.value

        if computation.validity.is_valid and computation.value is None:
            raise ValueError("valid feature computation returned no value")
        if not computation.validity.is_valid and computation.value is not None:
            raise ValueError("invalid feature computation returned a substitute value")
        result = FeatureResult.create(
            feature_id=metadata.feature_id,
            feature_version=metadata.feature_version,
            instrument_id=context.instrument_id,
            venue_id=context.venue_id,
            interval=context.interval,
            observation_ts_ns=context.observation_ts_ns,
            available_at_ns=TimestampNs(availability),
            computed_at_ns=computed_at_ns,
            value=computation.value,
            value_type=metadata.output_type,
            unit=metadata.output_unit,
            validity=computation.validity,
            parameter_hash=registration.parameter_hash,
            configuration_hash=context.configuration_hash,
            numerical_policy_version=context.numerical_policy_version,
            implementation_version=registration.feature.implementation_version,
            dataset_id=context.dataset_id,
            dataset_revision_id=context.dataset_revision_id,
            lineage_digest=(
                FeatureLineage(
                    str(context.event_id),
                    str(context.dataset_id),
                    str(context.dataset_revision_id),
                    observation.source_record_id,
                    (
                        *(item.feature_result_id for item in dependencies),
                        *computation.dependency_result_ids,
                    ),
                    computation.input_record_ids or (observation.source_record_id,),
                ).digest
            ),
            input_count=computation.input_count,
            warmup_required=computation.warmup_required,
            warmup_observed=computation.warmup_observed,
            exact_sign=computation.exact_sign,
        )
        if metadata.stateful:
            if computation.state is None:
                self._last_validity.pop(state_key, None)
                self._state_compatibility.pop(state_key, None)
            else:
                self._last_validity[state_key] = computation.validity.status
        if not metadata.stateful and computation.validity.is_valid:
            self.cache.put(
                FeatureCacheKey(
                    feature_id=metadata.feature_id,
                    feature_version=metadata.feature_version,
                    parameter_hash=registration.parameter_hash,
                    configuration_hash=context.configuration_hash,
                    instrument_id=str(context.instrument_id),
                    observation_ts_ns=context.observation_ts_ns.value,
                    dataset_id=str(context.dataset_id),
                    dataset_revision_id=str(context.dataset_revision_id),
                    lineage_digest=result.lineage_digest,
                    numerical_policy_version=context.numerical_policy_version,
                    implementation_version=registration.feature.implementation_version,
                ),
                result,
            )
        return result

    def snapshot(self, key: FeatureStateKey) -> FeatureSnapshot:
        registration = self.registry.get(FeatureId(key.feature_id), key.feature_version)
        state = self._states[key].snapshot()
        return FeatureSnapshot.create(
            feature_id=registration.feature_id,
            feature_version=key.feature_version,
            instrument_id=key.instrument_id,
            dataset_revision_id=key.dataset_revision_id,
            parameter_hash=key.parameter_hash,
            implementation_version=self._state_compatibility[key].implementation_version,
            configuration_hash=self._state_compatibility[key].configuration_hash,
            numerical_policy_version=self._state_compatibility[key].numerical_policy_version,
            last_processed_event_id=self._last_event_ids[key],
            last_observation_ts_ns=self._last_observation[key],
            validity_status=self._last_validity[key],
            operator_snapshots=state.operator_snapshots,
            scalar_state=state.scalar_state,
        )

    def restore(self, snapshot: FeatureSnapshot) -> None:
        from momentum_research_lab.features.base import FeatureStateSnapshot

        registration = self.registry.get(snapshot.feature_id, snapshot.feature_version)
        if registration.parameter_hash != snapshot.parameter_hash:
            raise ValueError("feature snapshot parameter hash mismatch")
        if registration.feature.implementation_version != snapshot.implementation_version:
            raise ValueError("feature snapshot implementation version mismatch")
        if not registration.metadata.stateful:
            raise ValueError("cannot restore state for a stateless feature")
        restored = registration.feature.restore_state(
            FeatureStateSnapshot(1, snapshot.operator_snapshots, snapshot.scalar_state)
        )
        key = FeatureStateKey(
            str(snapshot.feature_id),
            snapshot.feature_version,
            snapshot.parameter_hash,
            snapshot.instrument_id,
            snapshot.dataset_revision_id,
        )
        self._states[key] = restored
        self._last_observation[key] = snapshot.last_observation_ts_ns
        self._last_event_ids[key] = snapshot.last_processed_event_id
        self._last_validity[key] = snapshot.validity_status
        self._state_compatibility[key] = FeatureStateCompatibility(
            snapshot.implementation_version,
            snapshot.configuration_hash,
            snapshot.numerical_policy_version,
        )

    @property
    def state_keys(self) -> tuple[FeatureStateKey, ...]:
        return tuple(
            sorted(
                self._states,
                key=lambda item: (
                    item.feature_id,
                    item.feature_version,
                    item.parameter_hash,
                    item.instrument_id,
                    item.dataset_revision_id,
                ),
            )
        )
