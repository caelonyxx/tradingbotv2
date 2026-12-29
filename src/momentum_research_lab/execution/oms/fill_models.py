"""Deterministic next-open and fixture-capacity fill model interfaces."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from momentum_research_lab.domain.enums import OrderType
from momentum_research_lab.domain.primitives import Quantity
from momentum_research_lab.execution.oms.models import OrderRecord
from momentum_research_lab.execution.prices import ExecutionPrice


@dataclass(frozen=True, slots=True)
class FillSlice:
    quantity: Quantity
    ordinal: int

    def __post_init__(self) -> None:
        if self.quantity.amount <= 0:
            raise ValueError("fill slice quantity must be positive")
        if (
            isinstance(self.ordinal, bool)
            or not isinstance(self.ordinal, int)
            or self.ordinal < 0
        ):
            raise ValueError("fill slice ordinal must be a nonnegative integer")


@dataclass(frozen=True, slots=True)
class FillModelContext:
    order: OrderRecord
    execution_price: ExecutionPrice

    def __post_init__(self) -> None:
        eligible = self.order.intent.eligible_execution_timestamp_ns
        if eligible is None:
            raise ValueError("order has no eligible execution timestamp")
        if self.execution_price.timestamp_ns != eligible:
            raise ValueError("fill reference must be the exact eligible next-open timestamp")
        revision = self.order.intent.dataset_revision_id
        if revision is None or self.execution_price.dataset_revision_id != revision:
            raise ValueError("fill reference dataset revision differs from order")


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

    def generate(self, context: FillModelContext) -> tuple[FillSlice, ...]: ...


@dataclass(frozen=True, slots=True)
class NextOpenAssumedFullFill:
    """Explicit assumed-full-fill model; not a liquidity or executable-capacity claim."""

    model_id: str = "NEXT_OPEN_ASSUMED_FULL_FILL"
    model_version: str = "1.0.0"
    supported_order_types: tuple[OrderType, ...] = (OrderType.MARKET,)
    required_market_fields: tuple[str, ...] = ("open",)
    availability_requirements: tuple[str, ...] = (
        "exact-eligible-timestamp",
        "pinned-dataset-revision",
    )
    deterministic: bool = True
    fill_quantity_policy: str = "ALL_ACCEPTED_LEAVES"
    price_reference_policy: str = "EXACT_NEXT_OPEN"
    failure_policy: str = "EXPIRE_WITHOUT_SUBSTITUTE_PRICE"

    def generate(self, context: FillModelContext) -> tuple[FillSlice, ...]:
        if context.order.intent.order_type not in self.supported_order_types:
            raise ValueError("unsupported order type for next-open fill model")
        leaves = context.order.leaves_quantity
        if leaves.amount <= 0:
            return ()
        return (FillSlice(leaves, 0),)


@dataclass(frozen=True, slots=True)
class DeterministicPartialFillModel:
    """Fixture-only capacity model; quantities are explicit and never inferred from OHLCV."""

    fill_quantities: tuple[Decimal, ...]
    model_id: str = "FIXTURE_CAPACITY_LIMITED"
    model_version: str = "1.0.0"
    supported_order_types: tuple[OrderType, ...] = (OrderType.MARKET,)
    required_market_fields: tuple[str, ...] = ("open",)
    availability_requirements: tuple[str, ...] = (
        "exact-eligible-timestamp",
        "pinned-dataset-revision",
        "explicit-fixture-capacity",
    )
    deterministic: bool = True
    fill_quantity_policy: str = "EXPLICIT_PARTIAL_CAPACITY"
    price_reference_policy: str = "EXACT_NEXT_OPEN"
    failure_policy: str = "RETAIN_UNFILLED_LEAVES"

    def __post_init__(self) -> None:
        if not self.fill_quantities:
            raise ValueError("partial-fill fixture requires at least one quantity")
        if any(
            not isinstance(value, Decimal) or not value.is_finite() or value <= 0
            for value in self.fill_quantities
        ):
            raise ValueError("partial-fill quantities must be finite positive Decimals")

    def generate(self, context: FillModelContext) -> tuple[FillSlice, ...]:
        if context.order.intent.order_type not in self.supported_order_types:
            raise ValueError("unsupported order type for partial-fill model")
        total = sum(self.fill_quantities, Decimal(0))
        if total > context.order.leaves_quantity.amount:
            raise ValueError("fixture fill capacity exceeds accepted order leaves")
        return tuple(
            FillSlice(Quantity(quantity), ordinal)
            for ordinal, quantity in enumerate(self.fill_quantities)
        )
