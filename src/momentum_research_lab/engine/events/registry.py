"""Explicit event-to-payload registry with deterministic schema and phase validation."""

from __future__ import annotations

from dataclasses import dataclass

from momentum_research_lab.domain.enums import EventPhase, EventType
from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.engine.errors import EventSchemaError, UnsupportedEventError
from momentum_research_lab.engine.events.identifiers import canonical_event_id
from momentum_research_lab.engine.events.payloads import (
    BarClosePayload,
    BarOpenPayload,
    BookDeltaPayload,
    BookSnapshotPayload,
    CancelRejectedPayload,
    CashUpdatedPayload,
    CheckpointCreatedPayload,
    ClockAnomalyPayload,
    ConfigChangedPayload,
    DataGapPayload,
    DuplicateObservationPayload,
    FeatureInvalidatedPayload,
    FeatureUpdatedPayload,
    InstrumentStatusChangedPayload,
    InvalidObservationPayload,
    MarketDataReferencePayload,
    OrderAcknowledgedPayload,
    OrderCanceledPayload,
    OrderCreatedPayload,
    OrderFilledPayload,
    OrderPartiallyFilledPayload,
    OrderRejectedPayload,
    OrderSkippedPayload,
    PortfolioUpdatedPayload,
    PositionChangedPayload,
    ReplayCompletedPayload,
    ReplayInterruptedPayload,
    ReplayStartedPayload,
    RiskStateChangedPayload,
    SequenceGapPayload,
    SignalGeneratedPayload,
    StaleDataPayload,
    TargetDecisionPayload,
    TargetPortfolioProposedPayload,
    TimerPayload,
    TradePayload,
    ValuationUpdatedPayload,
)


@dataclass(frozen=True, slots=True)
class EventDefinition:
    event_type: EventType
    payload_type: type[object]
    schema_version: int
    producer_category: str
    phase: EventPhase | None = None

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version < 1
        ):
            raise ValueError("event schema version must be a positive integer")
        if not self.producer_category.strip():
            raise ValueError("producer_category must be nonempty")
        if self.phase is not None and not isinstance(self.phase, EventPhase):
            raise TypeError("event definition phase must be EventPhase")


class EventRegistry:
    def __init__(self) -> None:
        self._definitions: dict[EventType, EventDefinition] = {}

    def register(self, definition: EventDefinition) -> None:
        current = self._definitions.get(definition.event_type)
        if current is not None and current != definition:
            raise EventSchemaError(
                "conflicting event definition registration",
                context={"event_type": definition.event_type.value},
            )
        self._definitions[definition.event_type] = definition

    def definition(self, event_type: EventType) -> EventDefinition:
        try:
            return self._definitions[event_type]
        except KeyError as exc:
            raise UnsupportedEventError(
                "event type is not registered",
                context={"event_type": event_type.value},
            ) from exc

    def validate(self, event: EventEnvelope) -> EventDefinition:
        expected_event_id = canonical_event_id(
            run_id=event.run_id,
            barrier_ts_ns=event.barrier_ts_ns,
            source_priority=event.source_priority,
            source_sequence=event.source_sequence,
            ingest_sequence=event.ingest_sequence,
            event_type=event.event_type,
            instrument_id=event.instrument_id,
        )
        if event.event_id != expected_event_id:
            raise EventSchemaError(
                "event ID does not match the canonical run/order identity",
                context={"event_id": str(event.event_id), "expected_event_id": str(expected_event_id)},
            )
        definition = self.definition(event.event_type)
        if event.producer_category != definition.producer_category:
            raise EventSchemaError(
                "event producer category is not approved for this event type",
                context={
                    "event_type": event.event_type.value,
                    "expected_producer_category": definition.producer_category,
                    "actual_producer_category": event.producer_category,
                },
            )
        if event.schema_version != definition.schema_version:
            raise EventSchemaError(
                "unsupported event schema version",
                context={
                    "event_type": event.event_type.value,
                    "expected_version": definition.schema_version,
                    "actual_version": event.schema_version,
                },
            )
        if not isinstance(event.payload, definition.payload_type):
            raise EventSchemaError(
                "event payload does not match registered payload type",
                context={
                    "event_type": event.event_type.value,
                    "expected_payload_type": definition.payload_type.__name__,
                    "actual_payload_type": type(event.payload).__name__,
                },
            )
        if definition.phase is not None and event.phase is not definition.phase:
            raise EventSchemaError(
                "event phase does not match canonical event taxonomy",
                context={
                    "event_type": event.event_type.value,
                    "expected_phase": definition.phase.value,
                    "actual_phase": event.phase.value,
                },
            )
        return definition

    @property
    def definitions(self) -> tuple[EventDefinition, ...]:
        ordered = sorted(self._definitions, key=lambda item: item.value)
        return tuple(self._definitions[key] for key in ordered)


def build_default_event_registry() -> EventRegistry:
    """Build the complete Stage 1/4 taxonomy without import-time registration."""
    registry = EventRegistry()
    definitions = (
        EventDefinition(EventType.BAR_AVAILABLE, MarketDataReferencePayload, 1, "market-data"),
        EventDefinition(EventType.BAR_OPEN, BarOpenPayload, 1, "market-data", EventPhase.BAR_OPEN),
        EventDefinition(EventType.BAR_CLOSE, BarClosePayload, 1, "market-data", EventPhase.BAR_CLOSE),
        EventDefinition(EventType.TRADE, TradePayload, 1, "market-data", EventPhase.BAR_CLOSE),
        EventDefinition(EventType.BOOK_SNAPSHOT, BookSnapshotPayload, 1, "market-data", EventPhase.BAR_CLOSE),
        EventDefinition(EventType.BOOK_DELTA, BookDeltaPayload, 1, "market-data", EventPhase.BAR_CLOSE),
        EventDefinition(EventType.TIMER_FIRED, TimerPayload, 1, "timer"),
        EventDefinition(EventType.SCHEDULED_TASK_READY, TimerPayload, 1, "timer"),
        EventDefinition(EventType.DATA_GAP, DataGapPayload, 1, "data-quality", EventPhase.DATA_QUALITY),
        EventDefinition(EventType.INVALID_OBSERVATION, InvalidObservationPayload, 1, "data-quality", EventPhase.DATA_QUALITY),
        EventDefinition(EventType.INVALID_PRICE, InvalidObservationPayload, 1, "data-quality", EventPhase.DATA_QUALITY),
        EventDefinition(EventType.INVALID_QUANTITY, InvalidObservationPayload, 1, "data-quality", EventPhase.DATA_QUALITY),
        EventDefinition(EventType.DUPLICATE_OBSERVATION, DuplicateObservationPayload, 1, "data-quality", EventPhase.DATA_QUALITY),
        EventDefinition(EventType.DUPLICATE_RECORD, DuplicateObservationPayload, 1, "data-quality", EventPhase.DATA_QUALITY),
        EventDefinition(EventType.STALE_DATA, StaleDataPayload, 1, "data-quality", EventPhase.DATA_QUALITY),
        EventDefinition(EventType.CLOCK_ANOMALY, ClockAnomalyPayload, 1, "data-quality", EventPhase.DATA_QUALITY),
        EventDefinition(EventType.SEQUENCE_GAP, SequenceGapPayload, 1, "data-quality", EventPhase.DATA_QUALITY),
        EventDefinition(EventType.FEATURE_UPDATED, FeatureUpdatedPayload, 1, "feature", EventPhase.FEATURE),
        EventDefinition(EventType.FEATURE_INVALIDATED, FeatureInvalidatedPayload, 1, "feature", EventPhase.FEATURE),
        EventDefinition(EventType.SIGNAL_GENERATED, SignalGeneratedPayload, 1, "strategy", EventPhase.SIGNAL),
        EventDefinition(EventType.TARGET_PORTFOLIO_PROPOSED, TargetPortfolioProposedPayload, 1, "allocator", EventPhase.TARGET_PROPOSAL),
        EventDefinition(EventType.TARGET_ACCEPTED, TargetDecisionPayload, 1, "risk", EventPhase.RISK),
        EventDefinition(EventType.TARGET_REJECTED, TargetDecisionPayload, 1, "risk", EventPhase.RISK),
        EventDefinition(EventType.INSTRUMENT_STATUS_CHANGED, InstrumentStatusChangedPayload, 1, "instrument-registry", EventPhase.INSTRUMENT_METADATA),
        EventDefinition(EventType.PORTFOLIO_UPDATED, PortfolioUpdatedPayload, 1, "portfolio", EventPhase.EXECUTION_AND_LEDGER),
        EventDefinition(EventType.POSITION_CHANGED, PositionChangedPayload, 1, "portfolio", EventPhase.EXECUTION_AND_LEDGER),
        EventDefinition(EventType.CASH_UPDATED, CashUpdatedPayload, 1, "portfolio", EventPhase.EXECUTION_AND_LEDGER),
        EventDefinition(EventType.VALUATION_UPDATED, ValuationUpdatedPayload, 1, "valuation"),
        EventDefinition(EventType.ORDER_SKIPPED, OrderSkippedPayload, 1, "sizer", EventPhase.EXECUTION_AND_LEDGER),
        EventDefinition(EventType.ORDER_CREATED, OrderCreatedPayload, 1, "sizer", EventPhase.EXECUTION_AND_LEDGER),
        EventDefinition(EventType.ORDER_ACKNOWLEDGED, OrderAcknowledgedPayload, 1, "execution", EventPhase.EXECUTION_AND_LEDGER),
        EventDefinition(EventType.ORDER_PARTIALLY_FILLED, OrderPartiallyFilledPayload, 1, "execution", EventPhase.EXECUTION_AND_LEDGER),
        EventDefinition(EventType.ORDER_FILLED, OrderFilledPayload, 1, "execution", EventPhase.EXECUTION_AND_LEDGER),
        EventDefinition(EventType.ORDER_CANCELED, OrderCanceledPayload, 1, "execution", EventPhase.EXECUTION_AND_LEDGER),
        EventDefinition(EventType.ORDER_REJECTED, OrderRejectedPayload, 1, "execution", EventPhase.EXECUTION_AND_LEDGER),
        EventDefinition(EventType.CANCEL_REJECTED, CancelRejectedPayload, 1, "execution", EventPhase.EXECUTION_AND_LEDGER),
        EventDefinition(EventType.CONFIG_CHANGED, ConfigChangedPayload, 1, "system", EventPhase.CONFIG_AND_REPLAY),
        EventDefinition(EventType.CHECKPOINT_CREATED, CheckpointCreatedPayload, 1, "system", EventPhase.CHECKPOINT),
        EventDefinition(EventType.REPLAY_STARTED, ReplayStartedPayload, 1, "system", EventPhase.CONFIG_AND_REPLAY),
        EventDefinition(EventType.REPLAY_COMPLETED, ReplayCompletedPayload, 1, "system", EventPhase.CHECKPOINT),
        EventDefinition(EventType.REPLAY_INTERRUPTED, ReplayInterruptedPayload, 1, "system", EventPhase.CONFIG_AND_REPLAY),
        EventDefinition(EventType.RISK_STATE_CHANGED, RiskStateChangedPayload, 1, "risk", EventPhase.RISK),
    )
    for definition in definitions:
        registry.register(definition)
    return registry
