"""Deterministic fill quantity policies; no inferred opening liquidity."""

from dataclasses import dataclass
from typing import Protocol

from momentum_research_lab.domain.primitives import Quantity
from momentum_research_lab.execution.oms.order_records import OrderRecord


@dataclass(frozen=True, slots=True)
class FillAllocation:
    quantity: Quantity
    is_complete: bool

    def __post_init__(self) -> None:
        if self.quantity.amount <= 0:
            raise ValueError("fill allocation must be positive")


class FillModel(Protocol):
    @property
    def model_id(self) -> str: ...

    @property
    def model_version(self) -> str: ...

    @property
    def deterministic(self) -> bool: ...

    def allocate(self, order: OrderRecord) -> FillAllocation: ...


@dataclass(frozen=True, slots=True)
class NextOpenAssumedFullFill:
    model_id: str = "NEXT_OPEN_ASSUMED_FULL_FILL"
    model_version: str = "1.0.0"
    deterministic: bool = True

    def allocate(self, order: OrderRecord) -> FillAllocation:
        if order.leaves_quantity.amount <= 0:
            raise ValueError("completed order has no leaves quantity")
        return FillAllocation(order.leaves_quantity, True)


@dataclass(frozen=True, slots=True)
class CapacityLimitedFillModel:
    """Deterministic test/research model with explicitly supplied fixture capacity."""

    capacity: Quantity
    model_id: str = "DETERMINISTIC_CAPACITY_LIMITED"
    model_version: str = "1.0.0"
    deterministic: bool = True

    def __post_init__(self) -> None:
        if self.capacity.amount <= 0:
            raise ValueError("fixture capacity must be positive")

    def allocate(self, order: OrderRecord) -> FillAllocation:
        quantity = min(self.capacity.amount, order.leaves_quantity.amount)
        if quantity <= 0:
            raise ValueError("completed order has no leaves quantity")
        return FillAllocation(Quantity(quantity), quantity == order.leaves_quantity.amount)
