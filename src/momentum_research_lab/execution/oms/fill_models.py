"""Deterministic fill quantity policies; no inferred opening liquidity."""

from dataclasses import dataclass
from typing import Protocol

from momentum_research_lab.domain.enums import OrderType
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
    model_id: str
    model_version: str
    supported_order_types: tuple[OrderType, ...]
    required_market_fields: tuple[str, ...]
    availability_requirements: tuple[str, ...]
    deterministic: bool
    fill_quantity_policy: str
    price_reference_policy: str
    failure_policy: str

    def allocate(self, order: OrderRecord) -> FillAllocation: ...


@dataclass(frozen=True, slots=True)
class NextOpenAssumedFullFill:
    model_id: str = "NEXT_OPEN_ASSUMED_FULL_FILL"
    model_version: str = "1.0.0"
    supported_order_types: tuple[OrderType, ...] = (OrderType.MARKET,)
    required_market_fields: tuple[str, ...] = ("open_price", "event_timestamp", "dataset_revision")
    availability_requirements: tuple[str, ...] = ("exact_eligible_next_open",)
    deterministic: bool = True
    fill_quantity_policy: str = "FULL_ACCEPTED_LEAVES"
    price_reference_policy: str = "EXACT_NEXT_OPEN"
    failure_policy: str = "EXPIRE_WITHOUT_PRICE_FALLBACK"

    def allocate(self, order: OrderRecord) -> FillAllocation:
        if order.intent.order_type not in self.supported_order_types:
            raise ValueError("fill model does not support this order type")
        if order.leaves_quantity.amount <= 0:
            raise ValueError("completed order has no leaves quantity")
        return FillAllocation(order.leaves_quantity, True)


@dataclass(frozen=True, slots=True)
class CapacityLimitedFillModel:
    """Deterministic test/research model with explicitly supplied fixture capacity."""

    capacity: Quantity
    model_id: str = "DETERMINISTIC_CAPACITY_LIMITED"
    model_version: str = "1.0.0"
    supported_order_types: tuple[OrderType, ...] = (OrderType.MARKET,)
    required_market_fields: tuple[str, ...] = ("open_price", "event_timestamp", "dataset_revision")
    availability_requirements: tuple[str, ...] = (
        "exact_eligible_next_open",
        "explicit_fixture_capacity",
    )
    deterministic: bool = True
    fill_quantity_policy: str = "EXPLICIT_CAPACITY"
    price_reference_policy: str = "EXACT_NEXT_OPEN"
    failure_policy: str = "FAIL_CLOSED"

    def __post_init__(self) -> None:
        if self.capacity.amount <= 0:
            raise ValueError("fixture capacity must be positive")

    def allocate(self, order: OrderRecord) -> FillAllocation:
        if order.intent.order_type not in self.supported_order_types:
            raise ValueError("fill model does not support this order type")
        quantity = min(self.capacity.amount, order.leaves_quantity.amount)
        if quantity <= 0:
            raise ValueError("completed order has no leaves quantity")
        return FillAllocation(Quantity(quantity), quantity == order.leaves_quantity.amount)
