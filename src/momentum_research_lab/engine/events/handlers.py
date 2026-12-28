"""Explicit handler registration contracts for synchronous event dispatch."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.engine.events.results import HandlerResult

EventHandler = Callable[[EventEnvelope], HandlerResult]


@dataclass(frozen=True, slots=True)
class HandlerRegistration:
    handler_id: str
    event_types: frozenset[EventType]
    priority: int
    callback: EventHandler

    def __post_init__(self) -> None:
        if not self.handler_id.strip():
            raise ValueError("handler_id must be nonempty")
        if not isinstance(self.event_types, frozenset) or not self.event_types:
            raise ValueError("handler must subscribe to a nonempty frozenset of event types")
        if any(not isinstance(item, EventType) for item in self.event_types):
            raise TypeError("handler event_types must contain only EventType values")
        if isinstance(self.priority, bool) or not isinstance(self.priority, int):
            raise ValueError("handler priority must be an integer")
        if not callable(self.callback):
            raise TypeError("handler callback must be callable")
        if inspect.iscoroutinefunction(self.callback) or inspect.iscoroutinefunction(
            getattr(self.callback, "__call__", None)
        ):
            raise TypeError("event handlers must be synchronous")
