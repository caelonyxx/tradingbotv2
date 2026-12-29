"""Explicit finite-state transition table for simulated orders."""

from momentum_research_lab.execution.oms.models import LifecycleEvent, OrderState


TERMINAL_STATES = frozenset(
    {OrderState.FILLED, OrderState.CANCELED, OrderState.REJECTED, OrderState.EXPIRED}
)

_TRANSITIONS: dict[tuple[OrderState, LifecycleEvent], OrderState] = {
    (OrderState.NEW_PENDING, LifecycleEvent.VALIDATED): OrderState.ACKED,
    (OrderState.NEW_PENDING, LifecycleEvent.REJECT): OrderState.REJECTED,
    (OrderState.NEW_PENDING, LifecycleEvent.EXPIRE): OrderState.EXPIRED,
    (OrderState.ACKED, LifecycleEvent.PARTIAL_FILL): OrderState.PARTIALLY_FILLED,
    (OrderState.ACKED, LifecycleEvent.FULL_FILL): OrderState.FILLED,
    (OrderState.ACKED, LifecycleEvent.CANCEL_REQUEST): OrderState.CANCEL_PENDING,
    (OrderState.ACKED, LifecycleEvent.REPLACE_REQUEST): OrderState.REPLACE_PENDING,
    (OrderState.PARTIALLY_FILLED, LifecycleEvent.PARTIAL_FILL): OrderState.PARTIALLY_FILLED,
    (OrderState.PARTIALLY_FILLED, LifecycleEvent.FULL_FILL): OrderState.FILLED,
    (OrderState.PARTIALLY_FILLED, LifecycleEvent.CANCEL_REQUEST): OrderState.CANCEL_PENDING,
    (OrderState.PARTIALLY_FILLED, LifecycleEvent.REPLACE_REQUEST): OrderState.REPLACE_PENDING,
    (OrderState.CANCEL_PENDING, LifecycleEvent.PARTIAL_FILL): OrderState.PARTIALLY_FILLED,
    (OrderState.CANCEL_PENDING, LifecycleEvent.FULL_FILL): OrderState.FILLED,
    (OrderState.CANCEL_PENDING, LifecycleEvent.CANCEL_ACK): OrderState.CANCELED,
    (OrderState.REPLACE_PENDING, LifecycleEvent.PARTIAL_FILL): OrderState.REPLACE_PENDING,
    (OrderState.REPLACE_PENDING, LifecycleEvent.FULL_FILL): OrderState.FILLED,
    (OrderState.REPLACE_PENDING, LifecycleEvent.REPLACE_ACK): OrderState.ACKED,
    (OrderState.REPLACE_PENDING, LifecycleEvent.REPLACE_ACK_PARTIAL): OrderState.PARTIALLY_FILLED,
    (OrderState.REPLACE_PENDING, LifecycleEvent.REPLACE_REJECT): OrderState.ACKED,
    (OrderState.REPLACE_PENDING, LifecycleEvent.REPLACE_REJECT_PARTIAL): OrderState.PARTIALLY_FILLED,
    (OrderState.ACKED, LifecycleEvent.EXECUTION_REJECT): OrderState.REJECTED,
    (OrderState.PARTIALLY_FILLED, LifecycleEvent.EXECUTION_REJECT): OrderState.CANCELED,
    (OrderState.CANCEL_PENDING, LifecycleEvent.EXECUTION_REJECT): OrderState.CANCELED,
    (OrderState.REPLACE_PENDING, LifecycleEvent.EXECUTION_REJECT): OrderState.CANCELED,
    (OrderState.ACKED, LifecycleEvent.MARK_ORPHANED): OrderState.ORPHANED,
    (OrderState.PARTIALLY_FILLED, LifecycleEvent.MARK_ORPHANED): OrderState.ORPHANED,
    (OrderState.CANCEL_PENDING, LifecycleEvent.MARK_ORPHANED): OrderState.ORPHANED,
    (OrderState.REPLACE_PENDING, LifecycleEvent.MARK_ORPHANED): OrderState.ORPHANED,
    (OrderState.ACKED, LifecycleEvent.MARK_UNKNOWN): OrderState.UNKNOWN_RECONCILE,
    (OrderState.PARTIALLY_FILLED, LifecycleEvent.MARK_UNKNOWN): OrderState.UNKNOWN_RECONCILE,
    (OrderState.CANCEL_PENDING, LifecycleEvent.MARK_UNKNOWN): OrderState.UNKNOWN_RECONCILE,
    (OrderState.REPLACE_PENDING, LifecycleEvent.MARK_UNKNOWN): OrderState.UNKNOWN_RECONCILE,
    (OrderState.ORPHANED, LifecycleEvent.RECONCILED): OrderState.ACKED,
    (OrderState.ORPHANED, LifecycleEvent.RECONCILED_PARTIAL): OrderState.PARTIALLY_FILLED,
    (OrderState.UNKNOWN_RECONCILE, LifecycleEvent.RECONCILED): OrderState.ACKED,
    (OrderState.UNKNOWN_RECONCILE, LifecycleEvent.RECONCILED_PARTIAL): OrderState.PARTIALLY_FILLED,
}


class OrderStateMachine:
    """Pure transition lookup; terminal states never regress."""

    @staticmethod
    def transition(current: OrderState, event: LifecycleEvent) -> OrderState:
        if current in TERMINAL_STATES:
            raise ValueError(f"terminal order state {current.value} cannot transition")
        try:
            return _TRANSITIONS[(current, event)]
        except KeyError as exc:
            raise ValueError(
                f"invalid order transition: {current.value} + {event.value}"
            ) from exc

    @staticmethod
    def supports(current: OrderState, event: LifecycleEvent) -> bool:
        return (current, event) in _TRANSITIONS

    @staticmethod
    def transition_table() -> tuple[tuple[OrderState, LifecycleEvent, OrderState], ...]:
        return tuple(
            (state, event, next_state)
            for (state, event), next_state in sorted(
                _TRANSITIONS.items(), key=lambda item: (item[0][0].value, item[0][1].value)
            )
        )
