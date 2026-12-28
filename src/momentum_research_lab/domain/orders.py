"""Canonical order intent, execution report and fill records."""

from dataclasses import dataclass
from decimal import Decimal

from momentum_research_lab.domain.enums import LiquidityFlag, OrderSide, OrderStatus, OrderType
from momentum_research_lab.domain.identifiers import (
    FillId,
    InstrumentId,
    OrderId,
    RunId,
    StrategyId,
)
from momentum_research_lab.domain.primitives import Currency, Price, Quantity, TimestampNs


@dataclass(frozen=True, slots=True)
class OrderIntent:
    order_id: OrderId
    instrument_id: InstrumentId
    side: OrderSide
    order_type: OrderType
    requested_quantity: Quantity
    decision_ts_ns: TimestampNs
    strategy_id: StrategyId
    run_id: RunId
    price_limit: Price | None = None

    def __post_init__(self) -> None:
        if self.requested_quantity.amount <= 0:
            raise ValueError("requested order quantity must be positive")
        if self.order_type is OrderType.LIMIT and self.price_limit is None:
            raise ValueError("limit order requires price_limit")
        if self.order_type is OrderType.MARKET and self.price_limit is not None:
            raise ValueError("market order cannot define price_limit")


@dataclass(frozen=True, slots=True)
class ExecutionReport:
    order_id: OrderId
    status: OrderStatus
    accepted_quantity: Quantity
    filled_quantity: Quantity
    leaves_quantity: Quantity
    created_at_ns: TimestampNs
    updated_at_ns: TimestampNs
    average_fill_price: Price | None = None
    rejection_reason: str | None = None

    def __post_init__(self) -> None:
        if self.updated_at_ns.value < self.created_at_ns.value:
            raise ValueError("updated timestamp cannot precede creation timestamp")
        if self.filled_quantity.amount > self.accepted_quantity.amount:
            raise ValueError("filled quantity cannot exceed accepted quantity")
        if (
            self.filled_quantity.amount + self.leaves_quantity.amount
            != self.accepted_quantity.amount
        ):
            raise ValueError("filled plus leaves quantity must equal accepted quantity")
        if self.status is OrderStatus.REJECTED and not self.rejection_reason:
            raise ValueError("rejected order requires a rejection reason")


@dataclass(frozen=True, slots=True)
class Fill:
    fill_id: FillId
    order_id: OrderId
    instrument_id: InstrumentId
    side: OrderSide
    fill_quantity: Quantity
    fill_price: Price
    fee: Decimal
    fee_currency: Currency
    execution_ts_ns: TimestampNs
    liquidity_flag: LiquidityFlag = LiquidityFlag.UNKNOWN

    def __post_init__(self) -> None:
        if self.fill_quantity.amount <= 0:
            raise ValueError("fill quantity must be positive")
        if not self.fee.is_finite() or self.fee < 0:
            raise ValueError("fill fee must be finite and nonnegative")
