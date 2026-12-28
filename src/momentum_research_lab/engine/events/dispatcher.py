"""Synchronous deterministic event bus; state commits remain coordinator-owned."""

from __future__ import annotations

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.engine.errors import (
    HandlerExecutionError,
    HandlerRegistrationError,
    InvalidDerivedEventError,
    UnhandledEventError,
)
from momentum_research_lab.engine.events.handlers import HandlerRegistration
from momentum_research_lab.engine.events.idempotency import IdempotencyLedger
from momentum_research_lab.engine.events.identifiers import event_content_digest
from momentum_research_lab.engine.events.registry import EventRegistry
from momentum_research_lab.engine.events.results import (
    DispatchResult,
    DispatchStatus,
    HandlerResult,
)


class EventBus:
    """Validate and synchronously dispatch events in stable handler order.

    Handlers return transition proposals and derived envelopes. They must not
    commit shared state or perform external side effects. The caller is the
    single transaction coordinator: it commits state proposals first, then
    acknowledges the prepared dispatch with commit(). A failed commit must
    call abort() so the event remains eligible for deterministic retry.
    """

    def __init__(
        self, registry: EventRegistry, ledger: IdempotencyLedger | None = None
    ) -> None:
        self.registry = registry
        self.ledger = ledger if ledger is not None else IdempotencyLedger()
        self._handlers: dict[str, HandlerRegistration] = {}

    def register_handler(self, registration: HandlerRegistration) -> None:
        if registration.handler_id in self._handlers:
            raise HandlerRegistrationError(
                "handler identity is already registered",
                context={"handler_id": registration.handler_id},
            )
        self._handlers[registration.handler_id] = registration

    def handlers_for(self, event_type: EventType) -> tuple[HandlerRegistration, ...]:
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
        event_digest = event_content_digest(event)
        duplicate = self.ledger.begin(event.event_id, event.idempotency_key, event_digest)
        if duplicate is not None:
            return DispatchResult(
                event.event_id, DispatchStatus.DUPLICATE, duplicate_reason=duplicate
            )
        handlers = self.handlers_for(event.event_type)
        if not handlers:
            self.ledger.abort(event.event_id)
            raise UnhandledEventError(
                "no handler is registered for event type",
                context={"event_type": event.event_type.value},
            )

        results: list[HandlerResult] = []
        seen_derived_ids: set[str] = set()
        seen_transition_ids: set[str] = set()
        try:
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
                if (
                    not isinstance(result, HandlerResult)
                    or result.handler_id != registration.handler_id
                ):
                    raise HandlerExecutionError(
                        "handler returned an invalid result identity",
                        context={"handler_id": registration.handler_id},
                    )
                for transition in result.transitions:
                    if transition.transition_id in seen_transition_ids:
                        raise HandlerExecutionError(
                            "handlers proposed a duplicate transition identity",
                            context={"transition_id": transition.transition_id},
                        )
                    seen_transition_ids.add(transition.transition_id)
                for derived in result.derived_events:
                    try:
                        self.registry.validate(derived)
                    except Exception as exc:
                        raise InvalidDerivedEventError(
                            "handler produced an invalid derived event",
                            context={"parent_event_id": str(event.event_id)},
                        ) from exc
                    expected_correlation = event.correlation_id
                    if (
                        derived.run_id != event.run_id
                        or derived.causation_id != event.event_id
                        or derived.correlation_id != expected_correlation
                        or derived.event_id == event.event_id
                        or derived.ingest_sequence <= event.ingest_sequence
                        or derived.ordering_key <= event.ordering_key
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
        except Exception:
            self.ledger.abort(event.event_id)
            raise

        return DispatchResult(event.event_id, DispatchStatus.PREPARED, tuple(results))

    def commit(self, result: DispatchResult) -> None:
        """Mark the event applied after the state coordinator commits its proposals."""
        if result.status is not DispatchStatus.PREPARED:
            raise ValueError("only a prepared dispatch can be committed")
        self.ledger.commit(result.event_id)

    def abort(self, result: DispatchResult) -> None:
        """Release a prepared event after a failed coordinator transaction."""
        if result.status is not DispatchStatus.PREPARED:
            raise ValueError("only a prepared dispatch can be aborted")
        self.ledger.abort(result.event_id)
