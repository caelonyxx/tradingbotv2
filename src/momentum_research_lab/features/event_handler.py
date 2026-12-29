"""Stage 4 BAR_CLOSE adapter backed by Stage 3 pinned-revision PIT queries."""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from momentum_research_lab.data.storage.manifests import DatasetManifest
from momentum_research_lab.data.storage.query import DatasetQuery, MarketDataQueryService
from momentum_research_lab.data.storage.pit import PITCandidate
from momentum_research_lab.domain.enums import DatasetStatus, EventType
from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.domain.identifiers import RunId
from momentum_research_lab.domain.market_data import DailyBar
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine.events.handlers import HandlerRegistration
from momentum_research_lab.engine.events.identifiers import market_data_event_id
from momentum_research_lab.engine.events.payloads import MarketDataReferencePayload
from momentum_research_lab.engine.events.results import HandlerResult
from momentum_research_lab.features.events import publish_feature_batch
from momentum_research_lab.features.execution_context import FeatureContext, FeatureObservation
from momentum_research_lab.features.orchestration import FeatureOrchestrator


class Stage3MarketDataQuery(Protocol):
    """Narrow typed query surface used by the Stage 5 event adapter."""

    def manifest(self, query: DatasetQuery) -> DatasetManifest: ...

    def snapshot(self, query: DatasetQuery) -> tuple[DailyBar, ...]: ...


class PinnedRevisionBarResolver:
    """Resolve one exact BAR_CLOSE reference and revalidate its PIT availability."""

    def __init__(self, query_service: Stage3MarketDataQuery) -> None:
        self.query_service = query_service

    def resolve(self, event: EventEnvelope) -> DailyBar:
        if event.event_type is not EventType.BAR_CLOSE:
            raise ValueError("feature engine accepts only BAR_CLOSE events")
        payload = event.payload
        if not isinstance(payload, MarketDataReferencePayload):
            raise TypeError("BAR_CLOSE payload must be a MarketDataReferencePayload")
        if payload.event_kind != EventType.BAR_CLOSE.value or payload.valid_to_ns is None:
            raise ValueError("BAR_CLOSE payload must identify a completed interval")
        if event.available_at_ns is None or event.barrier_ts_ns is None:
            raise ValueError("BAR_CLOSE event requires logical availability and barrier timestamps")
        expected_event_id = market_data_event_id(
            source_id=payload.source_id,
            instrument_id=payload.instrument_id,
            interval=payload.valid_to_ns.value and "1d" or "1d",
            source_record_id=payload.source_record_id,
            source_revision_id=payload.source_revision_id,
        )
        if expected_event_id != event.event_id:
            raise ValueError("BAR_CLOSE event identity does not match its source reference")

        query = DatasetQuery(
            payload.dataset_id,
            payload.dataset_revision_id,
            (payload.instrument_id,),
            payload.valid_from_ns,
            payload.valid_to_ns,
        )
        manifest = self.query_service.manifest(query)
        if (
            manifest.dataset_id != payload.dataset_id
            or manifest.dataset_revision_id != payload.dataset_revision_id
        ):
            raise ValueError("resolved dataset manifest identity does not match BAR_CLOSE")
        if manifest.dataset_status not in (DatasetStatus.VALIDATED, DatasetStatus.FROZEN):
            raise ValueError("feature engine requires a validated or frozen dataset revision")
        if payload.instrument_id not in manifest.instrument_ids:
            raise ValueError("BAR_CLOSE instrument is absent from the pinned dataset manifest")
        if manifest.venue_id is None or manifest.interval is None:
            raise ValueError("pinned dataset manifest lacks venue or interval identity")

        bars = self.query_service.snapshot(query)
        matches = tuple(
            bar for bar in bars
            if bar.instrument_id == payload.instrument_id
            and bar.source_id == payload.source_id
            and bar.revision_id == payload.source_revision_id
            and bar.bar_start_ns == payload.valid_from_ns
            and bar.bar_end_ns == payload.valid_to_ns
            and bar.available_at_ns == event.available_at_ns
        )
        if len(matches) != 1:
            raise LookupError(
                "BAR_CLOSE must resolve to exactly one canonical bar in its pinned revision"
            )
        bar = matches[0]
        if bar.venue_id != manifest.venue_id or bar.interval != manifest.interval:
            raise ValueError("canonical bar venue or interval does not match dataset manifest")
        if event.barrier_ts_ns.value < bar.available_at_ns.value:
            raise ValueError("BAR_CLOSE barrier precedes canonical bar availability")

        candidate = PITCandidate(
            record=bar,
            instrument_id=bar.instrument_id,
            source_id=bar.source_id,
            valid_from_ns=bar.bar_end_ns,
            valid_to_ns=None,
            knowledge_ts_ns=bar.available_at_ns,
            as_of_ingest_ns=manifest.revision_available_at_ns,
            revision_seq=0,
            record_type="BAR_CLOSE",
        )
        pit_result = MarketDataQueryService.strict_pit(
            (candidate,),
            decision_ts_ns=event.available_at_ns,
            snapshot_cutoff_ns=manifest.revision_available_at_ns,
            instrument_ids=(payload.instrument_id,),
        )
        if pit_result.records != (bar,):
            raise ValueError("BAR_CLOSE record failed strict PIT availability selection")
        return bar


class FeatureBarCloseHandler:
    """EventBus handler that computes and returns deterministic feature events."""

    handler_id = "stage5.feature-orchestrator"

    def __init__(
        self,
        resolver: PinnedRevisionBarResolver,
        orchestrator: FeatureOrchestrator,
        *,
        run_id: RunId,
        configuration_hash: str,
        numerical_policy_version: str,
    ) -> None:
        if len(configuration_hash) != 64 or any(
            char not in "0123456789abcdef" for char in configuration_hash
        ):
            raise ValueError("configuration_hash must be a lowercase SHA-256 digest")
        if not numerical_policy_version.strip():
            raise ValueError("numerical_policy_version must be nonempty")
        self.resolver = resolver
        self.orchestrator = orchestrator
        self.run_id = run_id
        self.configuration_hash = configuration_hash
        self.numerical_policy_version = numerical_policy_version

    def registration(self, *, priority: int = 0) -> HandlerRegistration:
        return HandlerRegistration(
            self.handler_id,
            frozenset({EventType.BAR_CLOSE}),
            priority,
            self,
        )

    def __call__(self, event: EventEnvelope) -> HandlerResult:
        bar = self.resolver.resolve(event)
        payload = event.payload
        if not isinstance(payload, MarketDataReferencePayload):
            raise TypeError("BAR_CLOSE payload must be a MarketDataReferencePayload")
        if event.available_at_ns is None or event.barrier_ts_ns is None:
            raise ValueError("BAR_CLOSE event requires logical availability and barrier timestamps")
        context = FeatureContext(
            instrument_id=bar.instrument_id,
            venue_id=bar.venue_id,
            interval=bar.interval,
            observation_ts_ns=bar.bar_end_ns,
            available_at_ns=event.available_at_ns,
            dataset_id=payload.dataset_id,
            dataset_revision_id=payload.dataset_revision_id,
            run_id=self.run_id,
            event_id=event.event_id,
            configuration_hash=self.configuration_hash,
            feature_version="unbound",
            parameter_hash="0" * 64,
            numerical_policy_version=self.numerical_policy_version,
            strict_pit_mode=True,
        )
        observation = FeatureObservation(bar, context, payload.source_record_id)
        batch = self.orchestrator.process(
            observation,
            computed_at_ns=event.barrier_ts_ns,
        )
        derived_events: list[EventEnvelope] = []
        publish_feature_batch(
            batch,
            parent_event=event,
            computed_at_ns=event.barrier_ts_ns,
            publish=derived_events.append,
        )
        return HandlerResult(self.handler_id, derived_events=tuple(derived_events))
