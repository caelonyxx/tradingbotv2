"""Immutable handler and dispatch result contracts."""

from __future__ import annotations

from dataclasses import dataclass, fields, is_dataclass
from decimal import Decimal
from enum import Enum
from enum import StrEnum

from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.domain.identifiers import EventId


class DispatchStatus(StrEnum):
    PREPARED = "PREPARED"
    DUPLICATE = "DUPLICATE"


class DuplicateReason(StrEnum):
    EVENT_ID = "EVENT_ID"
    IDEMPOTENCY_KEY = "IDEMPOTENCY_KEY"
    EVENT_ID_IN_FLIGHT = "EVENT_ID_IN_FLIGHT"
    IDEMPOTENCY_KEY_IN_FLIGHT = "IDEMPOTENCY_KEY_IN_FLIGHT"


def _is_deeply_immutable(value: object) -> bool:
    if value is None or isinstance(value, (str, int, float, bool, bytes, Decimal, Enum)):
        return True
    if isinstance(value, tuple):
        return all(_is_deeply_immutable(item) for item in value)
    if isinstance(value, frozenset):
        return all(_is_deeply_immutable(item) for item in value)
    if is_dataclass(value):
        params = getattr(type(value), "__dataclass_params__", None)
        return bool(params and params.frozen) and all(
            _is_deeply_immutable(getattr(value, item.name)) for item in fields(value)
        )
    return False


@dataclass(frozen=True, slots=True)
class StateTransitionProposal:
    """A proposed transition; the event coordinator owns its eventual commit."""

    transition_id: str
    transition_type: str
    payload: object

    def __post_init__(self) -> None:
        if not self.transition_id.strip() or not self.transition_type.strip():
            raise ValueError("transition identity and type must be nonempty")
        if not _is_deeply_immutable(self.payload):
            raise TypeError("state transition payload must be deeply immutable")


@dataclass(frozen=True, slots=True)
class HandlerResult:
    handler_id: str
    transitions: tuple[StateTransitionProposal, ...] = ()
    derived_events: tuple[EventEnvelope, ...] = ()

    def __post_init__(self) -> None:
        if not self.handler_id.strip():
            raise ValueError("handler_id must be nonempty")
        if any(not isinstance(item, StateTransitionProposal) for item in self.transitions):
            raise TypeError("handler transitions must be StateTransitionProposal values")
        if any(not isinstance(item, EventEnvelope) for item in self.derived_events):
            raise TypeError("derived events must be EventEnvelope values")
        transition_ids = [item.transition_id for item in self.transitions]
        if len(transition_ids) != len(set(transition_ids)):
            raise ValueError("handler transition IDs must be unique")


@dataclass(frozen=True, slots=True)
class DispatchResult:
    event_id: EventId
    status: DispatchStatus
    handler_results: tuple[HandlerResult, ...] = ()
    duplicate_reason: DuplicateReason | None = None

    def __post_init__(self) -> None:
        if self.status is DispatchStatus.DUPLICATE and self.duplicate_reason is None:
            raise ValueError("duplicate dispatch result requires a duplicate reason")
        if self.status is DispatchStatus.PREPARED and self.duplicate_reason is not None:
            raise ValueError("prepared dispatch result cannot have a duplicate reason")
