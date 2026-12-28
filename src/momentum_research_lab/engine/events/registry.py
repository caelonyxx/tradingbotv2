"""Explicit event-to-payload registry with deterministic schema and phase validation."""

from __future__ import annotations

import json
import types
from dataclasses import dataclass, fields, is_dataclass
from decimal import Decimal
from enum import Enum
from typing import Any, Union, get_args, get_origin, get_type_hints

from momentum_research_lab.domain.enums import EventPhase, EventType
from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.domain.primitives import Price, Quantity, TimestampNs
from momentum_research_lab.engine.errors import EventSchemaError, UnsupportedEventError
from momentum_research_lab.engine.events.identifiers import (
    canonical_event_id,
    market_data_idempotency_key,
)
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
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


@dataclass(frozen=True, slots=True)
class EventDefinition:
    event_type: EventType
    payload_type: type[object]
    schema_version: int
    producer_category: str
    phase: EventPhase | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.event_type, EventType):
            raise TypeError("event definition event_type must be EventType")
        if not isinstance(self.payload_type, type) or not is_dataclass(self.payload_type):
            raise TypeError("event payload schemas must be dataclass types")
        payload_params = getattr(self.payload_type, "__dataclass_params__", None)
        if payload_params is None or not payload_params.frozen:
            raise TypeError("event payload schemas must be frozen dataclasses")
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


def _decode_value(value: object, target_type: object) -> object:
    """Decode canonical JSON primitives into an explicitly registered type."""
    origin = get_origin(target_type)
    args = get_args(target_type)
    if origin in {types.UnionType, Union}:
        if value is None:
            return None
        for candidate in args:
            try:
                return _decode_value(value, candidate)
            except (TypeError, ValueError, KeyError):
                continue
        raise TypeError(f"value cannot be decoded as {target_type}")
    if origin is tuple:
        if not isinstance(value, list):
            raise TypeError("tuple payload field must be a JSON array")
        if not args or args[-1] is Ellipsis:
            item_type = args[0] if args else object
            return tuple(_decode_value(item, item_type) for item in value)
        if len(value) != len(args):
            raise ValueError("fixed tuple payload field has the wrong length")
        return tuple(
            _decode_value(item, item_type)
            for item, item_type in zip(value, args, strict=True)
        )
    if target_type is Any or target_type is object:
        return value
    if target_type is TimestampNs:
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError("TimestampNs must decode from an integer")
        return TimestampNs(value)
    if target_type is Decimal:
        if not isinstance(value, str):
            raise TypeError("Decimal must decode from canonical string")
        return Decimal(value)
    if isinstance(target_type, type) and issubclass(target_type, Enum):
        return target_type(value)
    if target_type in {str, int, bool}:
        if target_type is int and (isinstance(value, bool) or not isinstance(value, int)):
            raise TypeError("integer field has non-integer JSON value")
        if target_type is bool and not isinstance(value, bool):
            raise TypeError("boolean field has non-boolean JSON value")
        if target_type is str and not isinstance(value, str):
            raise TypeError("string field has non-string JSON value")
        return value
    if isinstance(target_type, type) and issubclass(target_type, str):
        if not isinstance(value, str):
            raise TypeError("identifier must decode from a string")
        return target_type(value)
    if target_type in {Price, Quantity}:
        if not isinstance(value, dict) or set(value) != {"amount"}:
            raise TypeError("price and quantity must decode from amount objects")
        return target_type(Decimal(str(value["amount"])))
    if isinstance(target_type, type) and is_dataclass(target_type):
        if not isinstance(value, dict):
            raise TypeError(f"{target_type.__name__} must decode from a JSON object")
        hints = get_type_hints(target_type)
        expected = {item.name for item in fields(target_type)}
        if set(value) != expected:
            raise ValueError(f"{target_type.__name__} fields do not match registered schema")
        return target_type(**{name: _decode_value(value[name], hints[name]) for name in expected})
    raise TypeError(f"unsupported registered payload field type: {target_type}")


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
                context={
                    "event_id": str(event.event_id),
                    "expected_event_id": str(expected_event_id),
                },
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
        market_data_types = {
            EventType.BAR_AVAILABLE,
            EventType.BAR_OPEN,
            EventType.BAR_CLOSE,
            EventType.TRADE,
            EventType.BOOK_SNAPSHOT,
            EventType.BOOK_DELTA,
        }
        if event.event_type in market_data_types:
            reference = (
                event.payload
                if isinstance(event.payload, MarketDataReferencePayload)
                else getattr(event.payload, "reference", None)
            )
            if not isinstance(reference, MarketDataReferencePayload):
                raise EventSchemaError("market-data event requires an immutable record reference")
            if reference.event_kind != event.event_type.value:
                raise EventSchemaError("market-data reference event kind does not match envelope")
            if (
                event.source_id != reference.source_id
                or event.instrument_id != reference.instrument_id
            ):
                raise EventSchemaError(
                    "market-data source or instrument does not match its reference"
                )
            if event.source_record_ordinal is None:
                raise EventSchemaError("market-data event requires a source record ordinal")
            expected_key = market_data_idempotency_key(
                source_id=reference.source_id,
                instrument_id=reference.instrument_id,
                interval=reference.interval,
                source_record_id=reference.source_record_id,
                source_revision_id=reference.source_revision_id,
            )
            if event.idempotency_key != expected_key:
                raise EventSchemaError("market-data idempotency key does not match source revision")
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

    def serialize(self, event: EventEnvelope) -> bytes:
        """Validate and canonically serialize an event and its typed payload."""
        self.validate(event)
        return canonical_json_bytes(event)

    def deserialize(self, data: bytes) -> EventEnvelope:
        """Decode only registered event and payload schemas; reject unknown fields."""
        try:
            raw = json.loads(data)
            if not isinstance(raw, dict):
                raise TypeError("serialized event must be a JSON object")
            event_type = EventType(raw["event_type"])
            definition = self.definition(event_type)
            payload = _decode_value(raw["payload"], definition.payload_type)
            envelope_hints = get_type_hints(EventEnvelope)
            expected = {item.name for item in fields(EventEnvelope)}
            if set(raw) != expected:
                raise ValueError("event envelope fields do not match the registered schema")
            values = {
                name: _decode_value(raw[name], envelope_hints[name])
                for name in expected
                if name != "payload"
            }
            values["payload"] = payload
            event = EventEnvelope(**values)
            self.validate(event)
            return event
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise EventSchemaError(
                "serialized event cannot be decoded with the registered schema",
                context={"error": str(exc)},
            ) from exc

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
        EventDefinition(
            EventType.BAR_CLOSE, BarClosePayload, 1, "market-data", EventPhase.BAR_CLOSE
        ),
        EventDefinition(EventType.TRADE, TradePayload, 1, "market-data", EventPhase.BAR_CLOSE),
        EventDefinition(
            EventType.BOOK_SNAPSHOT,
            BookSnapshotPayload,
            1,
            "market-data",
            EventPhase.BAR_CLOSE,
        ),
        EventDefinition(
            EventType.BOOK_DELTA, BookDeltaPayload, 1, "market-data", EventPhase.BAR_CLOSE
        ),
        EventDefinition(EventType.TIMER_FIRED, TimerPayload, 1, "timer"),
        EventDefinition(EventType.SCHEDULED_TASK_READY, TimerPayload, 1, "timer"),
        EventDefinition(
            EventType.DATA_GAP, DataGapPayload, 1, "data-quality", EventPhase.DATA_QUALITY
        ),
        EventDefinition(
            EventType.INVALID_OBSERVATION,
            InvalidObservationPayload,
            1,
            "data-quality",
            EventPhase.DATA_QUALITY,
        ),
        EventDefinition(
            EventType.INVALID_PRICE,
            InvalidObservationPayload,
            1,
            "data-quality",
            EventPhase.DATA_QUALITY,
        ),
        EventDefinition(
            EventType.INVALID_QUANTITY,
            InvalidObservationPayload,
            1,
            "data-quality",
            EventPhase.DATA_QUALITY,
        ),
        EventDefinition(
            EventType.DUPLICATE_OBSERVATION,
            DuplicateObservationPayload,
            1,
            "data-quality",
            EventPhase.DATA_QUALITY,
        ),
        EventDefinition(
            EventType.DUPLICATE_RECORD,
            DuplicateObservationPayload,
            1,
            "data-quality",
            EventPhase.DATA_QUALITY,
        ),
        EventDefinition(
            EventType.STALE_DATA, StaleDataPayload, 1, "data-quality", EventPhase.DATA_QUALITY
        ),
        EventDefinition(
            EventType.CLOCK_ANOMALY,
            ClockAnomalyPayload,
            1,
            "data-quality",
            EventPhase.DATA_QUALITY,
        ),
        EventDefinition(
            EventType.SEQUENCE_GAP,
            SequenceGapPayload,
            1,
            "data-quality",
            EventPhase.DATA_QUALITY,
        ),
        EventDefinition(
            EventType.FEATURE_UPDATED, FeatureUpdatedPayload, 1, "feature", EventPhase.FEATURE
        ),
        EventDefinition(
            EventType.FEATURE_INVALIDATED,
            FeatureInvalidatedPayload,
            1,
            "feature",
            EventPhase.FEATURE,
        ),
        EventDefinition(
            EventType.SIGNAL_GENERATED, SignalGeneratedPayload, 1, "strategy", EventPhase.SIGNAL
        ),
        EventDefinition(
            EventType.TARGET_PORTFOLIO_PROPOSED,
            TargetPortfolioProposedPayload,
            1,
            "allocator",
            EventPhase.TARGET_PROPOSAL,
        ),
        EventDefinition(
            EventType.TARGET_ACCEPTED, TargetDecisionPayload, 1, "risk", EventPhase.RISK
        ),
        EventDefinition(
            EventType.TARGET_REJECTED, TargetDecisionPayload, 1, "risk", EventPhase.RISK
        ),
        EventDefinition(
            EventType.INSTRUMENT_STATUS_CHANGED,
            InstrumentStatusChangedPayload,
            1,
            "instrument-registry",
            EventPhase.INSTRUMENT_METADATA,
        ),
        EventDefinition(
            EventType.PORTFOLIO_UPDATED,
            PortfolioUpdatedPayload,
            1,
            "portfolio",
            EventPhase.EXECUTION_AND_LEDGER,
        ),
        EventDefinition(
            EventType.POSITION_CHANGED,
            PositionChangedPayload,
            1,
            "portfolio",
            EventPhase.EXECUTION_AND_LEDGER,
        ),
        EventDefinition(
            EventType.CASH_UPDATED,
            CashUpdatedPayload,
            1,
            "portfolio",
            EventPhase.EXECUTION_AND_LEDGER,
        ),
        EventDefinition(EventType.VALUATION_UPDATED, ValuationUpdatedPayload, 1, "valuation"),
        EventDefinition(
            EventType.ORDER_SKIPPED,
            OrderSkippedPayload,
            1,
            "sizer",
            EventPhase.EXECUTION_AND_LEDGER,
        ),
        EventDefinition(
            EventType.ORDER_CREATED,
            OrderCreatedPayload,
            1,
            "sizer",
            EventPhase.EXECUTION_AND_LEDGER,
        ),
        EventDefinition(
            EventType.ORDER_ACKNOWLEDGED,
            OrderAcknowledgedPayload,
            1,
            "execution",
            EventPhase.EXECUTION_AND_LEDGER,
        ),
        EventDefinition(
            EventType.ORDER_PARTIALLY_FILLED,
            OrderPartiallyFilledPayload,
            1,
            "execution",
            EventPhase.EXECUTION_AND_LEDGER,
        ),
        EventDefinition(
            EventType.ORDER_FILLED,
            OrderFilledPayload,
            1,
            "execution",
            EventPhase.EXECUTION_AND_LEDGER,
        ),
        EventDefinition(
            EventType.ORDER_CANCELED,
            OrderCanceledPayload,
            1,
            "execution",
            EventPhase.EXECUTION_AND_LEDGER,
        ),
        EventDefinition(
            EventType.ORDER_REJECTED,
            OrderRejectedPayload,
            1,
            "execution",
            EventPhase.EXECUTION_AND_LEDGER,
        ),
        EventDefinition(
            EventType.CANCEL_REJECTED,
            CancelRejectedPayload,
            1,
            "execution",
            EventPhase.EXECUTION_AND_LEDGER,
        ),
        EventDefinition(
            EventType.CONFIG_CHANGED,
            ConfigChangedPayload,
            1,
            "system",
            EventPhase.CONFIG_AND_REPLAY,
        ),
        EventDefinition(
            EventType.CHECKPOINT_CREATED,
            CheckpointCreatedPayload,
            1,
            "system",
            EventPhase.CHECKPOINT,
        ),
        EventDefinition(
            EventType.REPLAY_STARTED,
            ReplayStartedPayload,
            1,
            "system",
            EventPhase.CONFIG_AND_REPLAY,
        ),
        EventDefinition(
            EventType.REPLAY_COMPLETED,
            ReplayCompletedPayload,
            1,
            "system",
            EventPhase.CHECKPOINT,
        ),
        EventDefinition(
            EventType.REPLAY_INTERRUPTED,
            ReplayInterruptedPayload,
            1,
            "system",
            EventPhase.CONFIG_AND_REPLAY,
        ),
        EventDefinition(
            EventType.RISK_STATE_CHANGED, RiskStateChangedPayload, 1, "risk", EventPhase.RISK
        ),
    )
    for definition in definitions:
        registry.register(definition)
    return registry
