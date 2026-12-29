"""Append-only immutable order lifecycle history."""

from __future__ import annotations

from dataclasses import dataclass

from momentum_research_lab.execution.oms.models import OrderTransition


@dataclass(frozen=True, slots=True)
class OrderHistory:
    transitions: tuple[OrderTransition, ...]

    def __post_init__(self) -> None:
        event_ids = tuple(item.event_id for item in self.transitions)
        if len(event_ids) != len(set(event_ids)):
            raise ValueError("order history transition IDs must be unique")

    def for_order(self, order_id: str) -> tuple[OrderTransition, ...]:
        return tuple(item for item in self.transitions if item.order_id == order_id)

    def append(self, transition: OrderTransition) -> OrderHistory:
        if transition.event_id in {item.event_id for item in self.transitions}:
            raise ValueError("order transition cannot be overwritten or duplicated")
        return OrderHistory(self.transitions + (transition,))
