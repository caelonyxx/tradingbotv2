"""Append-only immutable order lifecycle transition history."""

from __future__ import annotations

from dataclasses import dataclass

from momentum_research_lab.execution.oms.order_records import OrderTransition


@dataclass(frozen=True, slots=True)
class OrderHistory:
    transitions: tuple[OrderTransition, ...] = ()

    def append(self, transition: OrderTransition) -> OrderHistory:
        if any(item.transition_id == transition.transition_id for item in self.transitions):
            existing = next(
                item for item in self.transitions if item.transition_id == transition.transition_id
            )
            if existing != transition:
                raise ValueError("transition ID was reused with conflicting content")
            return self
        return OrderHistory(self.transitions + (transition,))

    def for_order(self, order_id: str) -> tuple[OrderTransition, ...]:
        return tuple(item for item in self.transitions if str(item.order_id) == order_id)
