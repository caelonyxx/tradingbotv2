"""Synchronous deterministic event bus; state commits remain coordinator-owned."""

from __future__ import annotations

from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.engine.errors import (
    HandlerExecutionError,
    HandlerRegistrationError,
    InvalidDerivedEventError,
    UnhandledEventError,
)
from momentum_research_lab.engine.events.handlers import HandlerRegistration
from momentum_research_lab.engine.events.idempotency import IdempotencyLedger
from momentum_research_lab.engine.events.registry import EventRegistry
from momentum_research_lab.engine.events.results import (
    DispatchResult,
    DispatchStatus,
    DuplicateReason,
    HandlerResult,
)


class EventBus:
    """Validate and synchronously dispatch events in stable handler order.

    Handlers return transition proposals and derived envelopes. They must not
    commit shared state or perform external side effects. The caller is the
    single transaction coordinator and commits proposals only after success.
    """

    def __init__(
        self, registry: EventRegistry, ledger: IdempotencyLedger | None = None
    ) -> None:
        self.registry = registry
        self.ledger = ledger or IdempotencyLedger()
        self._handlers: dict[str, HandlerRegistration] = {}

    def register_handler(self, registration: HandlerRegistration) -> None:
        if registration.handler_id in self._handlers:
            raise HandlerRegistrationError(
                "handler identity is already registered",
                context={"handler_id": registration.handler_id},
            )
        for existing in self._handlers.values():
            overlap = existing.event_types.intersection(registration.event_types)
            if overlap and existing.handler_id == registration.handler_id:
                raise HandlerRegistrationError("duplicate handler registration")
        self._handlers[registration.handler_id] = registration

    def handlers_for(self, event_type: object) -> tuple[HandlerRegistration, ...]:
        return tuple(
            sorted(
                (
                    item
                    for item in self._handlers.values()
                    if event_type in item.event_types
                ),
                key=lambda item: (item.priority, item.handler_id),
            )
        )

    def dispatch(self, event: EventEnvelope) -> DispatchResult:
        self.registry.validate(event)
        duplicate = self.ledger.duplicate_reason(event.event_id, event.idempotency_key)
        if duplicate is not None:
            return DispatchResult(
                event.event_id, DispatchStatus.DUPLICATE, duplicate_reason=duplicate
            )
        handlers = self.handlers_for(event.event_type)
        if not handlers:
            raise UnhandledEventError(
                "no handler is registered for event type",
                context={"event_type": event.event_type.value},
            )

        results: list[HandlerResult] = []
        seen_derived_ids: set[str] = set()
        for registration in handlers:
            try:
                result = registration.callback(event)
            except Exception as exc:
                raise HandlerExecutionError(
                    "event handler raised an exception",
                    context={
                        "event_id": str(event.event_id),
                        "handler_id": registration.handler_id,
                    },
                ) from exc
            if not isinstance(result, HandlerResult) or result.handler_id != registration.handler_id:
                raise HandlerExecutionError(
                    "handler returned an invalid result identity",
                    context={"handler_id": registration.handler_id},
                )
            for derived in result.derived_events:
                try:
                    self.registry.validate(derived)
                except Exception as exc:
                    raise InvalidDerivedEventError(
                        "handler produced an invalid derived event",
                        context={"parent_event_id": str(event.event_id)},
                    ) from exc
                expected_correlation = event.correlation_id or event.event_id
                if (
                    derived.causation_id != event.event_id
                    or derived.correlation_id != expected_correlation
                    or derived.event_id == event.event_id
                    or str(derived.event_id) in seen_derived_ids
                ):
                    raise InvalidDerivedEventError(
                        "derived event identity or causal links are invalid",
                        context={
                            "parent_event_id": str(event.event_id),
                            "derived_event_id": str(derived.event_id),
                        },
                    )
                seen_derived_ids.add(str(derived.event_id))
            results.append(result)

        self.ledger.mark_applied(event.event_id, event.idempotency_key)
        return DispatchResult(event.event_id, DispatchStatus.APPLIED, tuple(results))
