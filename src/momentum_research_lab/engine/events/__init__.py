"""Public Stage 4 event infrastructure interfaces."""

from momentum_research_lab.engine.events.dispatcher import EventBus
from momentum_research_lab.engine.events.factory import bar_close_event
from momentum_research_lab.engine.events.handlers import HandlerRegistration
from momentum_research_lab.engine.events.idempotency import (
    IdempotencyLedger,
    IdempotencySnapshot,
)
from momentum_research_lab.engine.events.identifiers import (
    derived_event_id,
    event_content_digest,
    event_idempotency_key,
    market_data_event_id,
)
from momentum_research_lab.engine.events.payloads import (
    DataQualityPayload,
    EntityReferencePayload,
    MarketDataReferencePayload,
    SystemPayload,
    TimerPayload,
)
from momentum_research_lab.engine.events.registry import (
    EventDefinition,
    EventRegistry,
    build_default_event_registry,
)
from momentum_research_lab.engine.events.results import (
    DispatchResult,
    DispatchStatus,
    DuplicateReason,
    HandlerResult,
    StateTransitionProposal,
)

__all__ = [
    "DataQualityPayload",
    "DispatchResult",
    "DispatchStatus",
    "DuplicateReason",
    "EntityReferencePayload",
    "EventBus",
    "EventDefinition",
    "EventRegistry",
    "HandlerRegistration",
    "HandlerResult",
    "IdempotencyLedger",
    "IdempotencySnapshot",
    "MarketDataReferencePayload",
    "StateTransitionProposal",
    "SystemPayload",
    "TimerPayload",
    "bar_close_event",
    "build_default_event_registry",
    "derived_event_id",
    "event_content_digest",
    "event_idempotency_key",
    "market_data_event_id",
]
