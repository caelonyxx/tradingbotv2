"""Canonical order intent, execution report and fill records."""

from dataclasses import dataclass
from decimal import Decimal

from momentum_research_lab.domain.enums import LiquidityFlag, OrderSide, OrderStatus, OrderType
from momentum_research_lab.domain.identifiers import (
    DatasetRevisionId,
    FillId,
    InstrumentId,
    OrderId,
    RunId,
    StrategyId,
    VenueId,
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
    account_id: str | None = None
    strategy_version: str | None = None
    proposal_id: str | None = None
    venue_id: VenueId | None = None
    target_quantity: Quantity | None = None
    current_quantity: Decimal | None = None
    decision_reference_price: Price | None = None
    eligible_execution_timestamp_ns: TimestampNs | None = None
    quantity_step: Quantity | None = None
    metadata_revision_id: str | None = None
    execution_model_id: str | None = None
    configuration_hash: str | None = None
    dataset_revision_id: DatasetRevisionId | None = None
    idempotency_key: str | None = None
    minimum_quantity: Quantity | None = None
    maximum_quantity: Quantity | None = None
    minimum_notional: Decimal | None = None
    maximum_notional: Decimal | None = None
    same_timestamp_phase_ordered: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.same_timestamp_phase_ordered, bool):
            raise TypeError("same_timestamp_phase_ordered must be boolean")
        if self.requested_quantity.amount <= 0:
            raise ValueError("requested order quantity must be positive")
        if self.order_type is OrderType.LIMIT and self.price_limit is None:
            raise ValueError("limit order requires price_limit")
        if self.order_type is OrderType.MARKET and self.price_limit is not None:
            raise ValueError("market order cannot define price_limit")
        if self.eligible_execution_timestamp_ns is not None:
            if self.eligible_execution_timestamp_ns.value < self.decision_ts_ns.value:
                raise ValueError("execution eligibility cannot precede decision time")
            if (
                self.eligible_execution_timestamp_ns == self.decision_ts_ns
            ) != self.same_timestamp_phase_ordered:
                raise ValueError(
                    "same-timestamp execution requires explicit phase-order authorization"
                )
        if self.target_quantity is not None and self.target_quantity.amount < 0:
            raise ValueError("target quantity must be nonnegative")
        if self.current_quantity is not None and not isinstance(self.current_quantity, Decimal):
            raise TypeError("current quantity must use Decimal")
        if self.current_quantity is not None and (
            not self.current_quantity.is_finite() or self.current_quantity < 0
        ):
            raise ValueError("current quantity must be finite and nonnegative")
        if self.quantity_step is not None and self.quantity_step.amount <= 0:
            raise ValueError("quantity step must be positive")
        if self.minimum_quantity is not None and self.minimum_quantity.amount <= 0:
            raise ValueError("minimum quantity must be positive")
        if self.maximum_quantity is not None and self.maximum_quantity.amount <= 0:
            raise ValueError("maximum quantity must be positive")
        if self.minimum_notional is not None and (
            not self.minimum_notional.is_finite() or self.minimum_notional < 0
        ):
            raise ValueError("minimum notional must be finite and nonnegative")
        if self.maximum_notional is not None and (
            not self.maximum_notional.is_finite() or self.maximum_notional < 0
        ):
            raise ValueError("maximum notional must be finite and nonnegative")
        if (
            self.minimum_quantity is not None
            and self.maximum_quantity is not None
            and self.maximum_quantity.amount < self.minimum_quantity.amount
        ):
            raise ValueError("maximum quantity cannot be below minimum quantity")
        if (
            self.minimum_notional is not None
            and self.maximum_notional is not None
            and self.maximum_notional < self.minimum_notional
        ):
            raise ValueError("maximum notional cannot be below minimum notional")
        for name in (
            "account_id",
            "strategy_version",
            "execution_model_id",
            "metadata_revision_id",
        ):
            value = getattr(self, name)
            if value is not None and not value.strip():
                raise ValueError(f"{name} must be nonempty when supplied")
        for name in ("proposal_id", "configuration_hash", "idempotency_key"):
            value = getattr(self, name)
            if value is not None and (
                len(value) != 64 or any(char not in "0123456789abcdef" for char in value)
            ):
                raise ValueError(f"{name} must be lowercase SHA-256 when supplied")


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
