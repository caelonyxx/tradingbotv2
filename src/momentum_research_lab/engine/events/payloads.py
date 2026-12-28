"""Versioned, category-specific typed payload contracts for engine events."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from momentum_research_lab.domain.enums import (
    InstrumentStatus,
    LiquidityFlag,
    OrderSide,
    OrderType,
    SignalDirection,
)
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    EventId,
    FillId,
    InstrumentId,
    OrderId,
    RunId,
    SourceId,
    StrategyId,
)
from momentum_research_lab.domain.primitives import Currency, Price, Quantity, TimestampNs


def _nonempty(value: str, field: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be nonempty")


def _finite_nonnegative(value: Decimal, field: str) -> None:
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise ValueError(f"{field} must be a finite nonnegative Decimal")


@dataclass(frozen=True, slots=True)
class MarketDataReferencePayload:
    """Reference an immutable Stage 3 record instead of copying an arbitrary row."""

    dataset_id: DatasetId
    dataset_revision_id: DatasetRevisionId
    instrument_id: InstrumentId
    source_id: SourceId
    source_record_id: str
    source_revision_id: str
    interval: str
    event_kind: str
    valid_from_ns: TimestampNs
    valid_to_ns: TimestampNs | None = None

    def __post_init__(self) -> None:
        _nonempty(self.source_record_id, "source_record_id")
        _nonempty(self.source_revision_id, "source_revision_id")
        _nonempty(self.interval, "interval")
        _nonempty(self.event_kind, "event_kind")
        if self.valid_to_ns is not None and self.valid_to_ns.value <= self.valid_from_ns.value:
            raise ValueError("market-data valid-to must follow valid-from")


@dataclass(frozen=True, slots=True)
class BarOpenPayload:
    reference: MarketDataReferencePayload
    open_price: Price

    def __post_init__(self) -> None:
        if not isinstance(self.reference, MarketDataReferencePayload):
            raise TypeError("BAR_OPEN requires a market-data reference")
        if not isinstance(self.open_price, Price):
            raise TypeError("BAR_OPEN open_price must be Price")


@dataclass(frozen=True, slots=True)
class BarClosePayload:
    reference: MarketDataReferencePayload
    open_price: Price
    high_price: Price
    low_price: Price
    close_price: Price
    base_volume: Decimal
    quote_volume: Decimal
    trade_count: int | None = None
    flags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.reference, MarketDataReferencePayload):
            raise TypeError("BAR_CLOSE requires a market-data reference")
        prices = (self.open_price, self.high_price, self.low_price, self.close_price)
        if any(not isinstance(item, Price) for item in prices):
            raise TypeError("BAR_CLOSE OHLC fields must be Price")
        if self.high_price.amount < max(
            self.open_price.amount, self.low_price.amount, self.close_price.amount
        ):
            raise ValueError("BAR_CLOSE high must contain all OHLC prices")
        if self.low_price.amount > min(
            self.open_price.amount, self.high_price.amount, self.close_price.amount
        ):
            raise ValueError("BAR_CLOSE low must contain all OHLC prices")
        _finite_nonnegative(self.base_volume, "base_volume")
        _finite_nonnegative(self.quote_volume, "quote_volume")
        if self.trade_count is not None and (
            isinstance(self.trade_count, bool)
            or not isinstance(self.trade_count, int)
            or self.trade_count < 0
        ):
            raise ValueError("trade_count must be nonnegative when supplied")
        if any(not item.strip() for item in self.flags):
            raise ValueError("BAR_CLOSE flags must be nonempty strings")


@dataclass(frozen=True, slots=True)
class TradePayload:
    reference: MarketDataReferencePayload
    trade_id: str
    price: Price
    quantity: Quantity
    side: OrderSide | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.reference, MarketDataReferencePayload):
            raise TypeError("TRADE requires a market-data reference")
        _nonempty(self.trade_id, "trade_id")
        if not isinstance(self.price, Price) or not isinstance(self.quantity, Quantity):
            raise TypeError("trade price and quantity must use canonical primitives")
        if self.price.amount <= 0 or self.quantity.amount <= 0:
            raise ValueError("trade price and quantity must be positive")


@dataclass(frozen=True, slots=True)
class BookLevel:
    price: Price
    quantity: Quantity

    def __post_init__(self) -> None:
        if not isinstance(self.price, Price) or not isinstance(self.quantity, Quantity):
            raise TypeError("book level requires Price and Quantity")
        if self.price.amount <= 0 or self.quantity.amount <= 0:
            raise ValueError("book level price and quantity must be positive")


@dataclass(frozen=True, slots=True)
class BookSnapshotPayload:
    reference: MarketDataReferencePayload
    sequence: int
    bids: tuple[BookLevel, ...]
    asks: tuple[BookLevel, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.reference, MarketDataReferencePayload):
            raise TypeError("book snapshot requires a market-data reference")
        if (
            isinstance(self.sequence, bool)
            or not isinstance(self.sequence, int)
            or self.sequence < 0
        ):
            raise ValueError("book snapshot sequence must be a nonnegative integer")
        if any(not isinstance(item, BookLevel) for item in (*self.bids, *self.asks)):
            raise TypeError("book snapshot levels must be BookLevel values")
        if not self.bids or not self.asks:
            raise ValueError("book snapshot requires both bids and asks")
        if any(
            self.bids[index].price.amount < self.bids[index + 1].price.amount
            for index in range(len(self.bids) - 1)
        ):
            raise ValueError("book bids must be sorted descending")
        if any(
            self.asks[index].price.amount > self.asks[index + 1].price.amount
            for index in range(len(self.asks) - 1)
        ):
            raise ValueError("book asks must be sorted ascending")
        if self.bids[0].price.amount >= self.asks[0].price.amount:
            raise ValueError("book snapshot must be uncrossed")


@dataclass(frozen=True, slots=True)
class BookDeltaPayload:
    reference: MarketDataReferencePayload
    first_sequence: int
    final_sequence: int
    previous_sequence: int
    bid_updates: tuple[BookLevel, ...]
    ask_updates: tuple[BookLevel, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.reference, MarketDataReferencePayload):
            raise TypeError("book delta requires a market-data reference")
        if any(
            isinstance(item, bool) or not isinstance(item, int) or item < 0
            for item in (self.first_sequence, self.final_sequence, self.previous_sequence)
        ):
            raise ValueError("book delta sequences must be nonnegative integers")
        if self.first_sequence != self.previous_sequence + 1:
            raise ValueError("book delta sequence must follow previous sequence")
        if self.final_sequence < self.first_sequence:
            raise ValueError("book delta final sequence must not precede first")
        if any(not isinstance(item, BookLevel) for item in (*self.bid_updates, *self.ask_updates)):
            raise TypeError("book delta updates must be BookLevel values")


@dataclass(frozen=True, slots=True)
class TimerPayload:
    timer_id: str
    scheduled_at_ns: TimestampNs
    recurrence_index: int = 0

    def __post_init__(self) -> None:
        _nonempty(self.timer_id, "timer_id")
        if (
            isinstance(self.recurrence_index, bool)
            or not isinstance(self.recurrence_index, int)
            or self.recurrence_index < 0
        ):
            raise ValueError("recurrence_index must be a nonnegative integer")


@dataclass(frozen=True, slots=True)
class DataQualityPayload:
    anomaly_code: str
    severity: str
    description: str
    source_record_id: str | None = None

    def __post_init__(self) -> None:
        _nonempty(self.anomaly_code, "anomaly_code")
        _nonempty(self.severity, "severity")
        _nonempty(self.description, "description")


@dataclass(frozen=True, slots=True)
class DataGapPayload:
    source_id: SourceId
    instrument_id: InstrumentId
    start_ns: TimestampNs
    end_ns: TimestampNs
    expected_count: int
    observed_count: int

    def __post_init__(self) -> None:
        if self.end_ns.value <= self.start_ns.value:
            raise ValueError("data gap end must follow start")
        if any(
            isinstance(item, bool) or not isinstance(item, int) or item < 0
            for item in (self.expected_count, self.observed_count)
        ):
            raise ValueError("data gap counts must be nonnegative integers")
        if self.observed_count > self.expected_count:
            raise ValueError("observed gap count cannot exceed expected count")


@dataclass(frozen=True, slots=True)
class InvalidObservationPayload:
    source_id: SourceId
    source_record_id: str
    field_name: str
    raw_value: str
    reason: str

    def __post_init__(self) -> None:
        for name in ("source_record_id", "field_name", "reason"):
            _nonempty(getattr(self, name), name)


@dataclass(frozen=True, slots=True)
class DuplicateObservationPayload:
    source_id: SourceId
    natural_key: str
    payload_digest: str
    duplicate_count: int

    def __post_init__(self) -> None:
        _nonempty(self.natural_key, "natural_key")
        if len(self.payload_digest) != 64:
            raise ValueError("payload_digest must be SHA-256")
        if self.duplicate_count < 1:
            raise ValueError("duplicate_count must be positive")


@dataclass(frozen=True, slots=True)
class StaleDataPayload:
    source_id: SourceId
    age_ns: int
    threshold_ns: int

    def __post_init__(self) -> None:
        if any(
            isinstance(item, bool) or not isinstance(item, int) or item < 0
            for item in (self.age_ns, self.threshold_ns)
        ):
            raise ValueError("stale-data age and threshold must be nonnegative integers")


@dataclass(frozen=True, slots=True)
class ClockAnomalyPayload:
    source_id: SourceId
    observed_ts_ns: TimestampNs
    expected_ts_ns: TimestampNs
    reason: str

    def __post_init__(self) -> None:
        _nonempty(self.reason, "reason")


@dataclass(frozen=True, slots=True)
class SequenceGapPayload:
    source_id: SourceId
    expected_sequence: int
    observed_sequence: int

    def __post_init__(self) -> None:
        if any(
            isinstance(item, bool) or not isinstance(item, int) or item < 0
            for item in (self.expected_sequence, self.observed_sequence)
        ):
            raise ValueError("source sequences must be nonnegative integers")
        if self.observed_sequence <= self.expected_sequence:
            raise ValueError("observed sequence must exceed expected sequence")


@dataclass(frozen=True, slots=True)
class FeatureUpdatedPayload:
    feature_id: str
    feature_version: int
    value: Decimal | None
    input_event_ids: tuple[EventId, ...]

    def __post_init__(self) -> None:
        _nonempty(self.feature_id, "feature_id")
        if (
            isinstance(self.feature_version, bool)
            or not isinstance(self.feature_version, int)
            or self.feature_version < 1
        ):
            raise ValueError("feature_version must be a positive integer")
        if self.value is not None and not self.value.is_finite():
            raise ValueError("feature value must be finite")


@dataclass(frozen=True, slots=True)
class FeatureInvalidatedPayload:
    feature_id: str
    reason: str

    def __post_init__(self) -> None:
        _nonempty(self.feature_id, "feature_id")
        _nonempty(self.reason, "reason")


@dataclass(frozen=True, slots=True)
class SignalGeneratedPayload:
    strategy_id: StrategyId
    signal_id: str
    direction: SignalDirection
    reason: str
    feature_event_ids: tuple[EventId, ...]

    def __post_init__(self) -> None:
        _nonempty(self.signal_id, "signal_id")
        _nonempty(self.reason, "reason")


@dataclass(frozen=True, slots=True)
class TargetPortfolioProposedPayload:
    proposal_id: str
    weights: tuple[tuple[InstrumentId, Decimal], ...]

    def __post_init__(self) -> None:
        _nonempty(self.proposal_id, "proposal_id")
        identifiers = [item[0] for item in self.weights]
        if len(identifiers) != len(set(identifiers)):
            raise ValueError("target portfolio contains duplicate instruments")
        for instrument_id, weight in self.weights:
            if not isinstance(instrument_id, InstrumentId):
                raise TypeError("target weight keys must be InstrumentId values")
            if not isinstance(weight, Decimal) or not weight.is_finite() or weight < 0:
                raise ValueError("target weights must be finite nonnegative Decimals")
        if sum((weight for _, weight in self.weights), Decimal(0)) > Decimal(1):
            raise ValueError("target portfolio weights must sum to at most one")


@dataclass(frozen=True, slots=True)
class TargetDecisionPayload:
    proposal_id: str
    accepted: bool
    reason: str

    def __post_init__(self) -> None:
        _nonempty(self.proposal_id, "proposal_id")
        _nonempty(self.reason, "reason")


@dataclass(frozen=True, slots=True)
class PortfolioUpdatedPayload:
    portfolio_id: str
    revision_id: str
    effective_at_ns: TimestampNs

    def __post_init__(self) -> None:
        _nonempty(self.portfolio_id, "portfolio_id")
        _nonempty(self.revision_id, "revision_id")


@dataclass(frozen=True, slots=True)
class PositionChangedPayload:
    instrument_id: InstrumentId
    before_quantity: Decimal
    after_quantity: Decimal
    fill_id: FillId

    def __post_init__(self) -> None:
        if not self.before_quantity.is_finite() or not self.after_quantity.is_finite():
            raise ValueError("position quantities must be finite")


@dataclass(frozen=True, slots=True)
class CashUpdatedPayload:
    currency: Currency
    delta: Decimal
    balance: Decimal

    def __post_init__(self) -> None:
        if not self.delta.is_finite() or not self.balance.is_finite() or self.balance < 0:
            raise ValueError("cash delta and nonnegative balance must be finite")


@dataclass(frozen=True, slots=True)
class ValuationUpdatedPayload:
    portfolio_id: str
    nav: Decimal
    currency: Currency
    mark_event_ids: tuple[EventId, ...]

    def __post_init__(self) -> None:
        _nonempty(self.portfolio_id, "portfolio_id")
        if not self.nav.is_finite():
            raise ValueError("NAV must be finite")


@dataclass(frozen=True, slots=True)
class OrderCreatedPayload:
    order_id: OrderId
    instrument_id: InstrumentId
    side: OrderSide
    order_type: OrderType
    quantity: Quantity
    decision_ts_ns: TimestampNs
    strategy_id: StrategyId | None = None
    price_limit: Price | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.quantity, Quantity) or self.quantity.amount <= 0:
            raise ValueError("order quantity must be positive")
        if self.order_type is OrderType.LIMIT and self.price_limit is None:
            raise ValueError("limit order requires a price limit")
        if self.price_limit is not None and self.price_limit.amount <= 0:
            raise ValueError("order price limit must be positive")


@dataclass(frozen=True, slots=True)
class OrderAcknowledgedPayload:
    order_id: OrderId
    acknowledged_at_ns: TimestampNs
    accepted_quantity: Quantity

    def __post_init__(self) -> None:
        if self.accepted_quantity.amount <= 0:
            raise ValueError("acknowledged quantity must be positive")


@dataclass(frozen=True, slots=True)
class OrderPartiallyFilledPayload:
    order_id: OrderId
    fill_id: FillId
    quantity: Quantity
    price: Price
    fee: Decimal
    fee_currency: Currency
    liquidity: LiquidityFlag = LiquidityFlag.UNKNOWN

    def __post_init__(self) -> None:
        if self.quantity.amount <= 0 or self.price.amount <= 0:
            raise ValueError("fill quantity and price must be positive")
        _finite_nonnegative(self.fee, "fee")


@dataclass(frozen=True, slots=True)
class OrderFilledPayload(OrderPartiallyFilledPayload):
    pass


@dataclass(frozen=True, slots=True)
class OrderCanceledPayload:
    order_id: OrderId
    reason: str

    def __post_init__(self) -> None:
        _nonempty(self.reason, "reason")


@dataclass(frozen=True, slots=True)
class OrderRejectedPayload:
    order_id: OrderId
    reason: str

    def __post_init__(self) -> None:
        _nonempty(self.reason, "reason")


@dataclass(frozen=True, slots=True)
class CancelRejectedPayload:
    order_id: OrderId
    reason: str

    def __post_init__(self) -> None:
        _nonempty(self.reason, "reason")


@dataclass(frozen=True, slots=True)
class OrderSkippedPayload:
    instrument_id: InstrumentId
    side: OrderSide
    quantity: Quantity
    reason: str

    def __post_init__(self) -> None:
        if self.quantity.amount < 0:
            raise ValueError("skipped order quantity must be nonnegative")
        _nonempty(self.reason, "reason")


@dataclass(frozen=True, slots=True)
class InstrumentStatusChangedPayload:
    instrument_id: InstrumentId
    status: InstrumentStatus
    effective_from_ns: TimestampNs
    effective_to_ns: TimestampNs | None
    source_revision_id: str

    def __post_init__(self) -> None:
        _nonempty(self.source_revision_id, "source_revision_id")
        if (
            self.effective_to_ns is not None
            and self.effective_to_ns.value <= self.effective_from_ns.value
        ):
            raise ValueError("instrument status effective-to must follow effective-from")


@dataclass(frozen=True, slots=True)
class SystemPayload:
    action: str
    run_id: RunId | None = None
    correlation_id: EventId | None = None
    detail: str | None = None

    def __post_init__(self) -> None:
        _nonempty(self.action, "action")


@dataclass(frozen=True, slots=True)
class ConfigChangedPayload:
    config_hash: str
    config_version: str

    def __post_init__(self) -> None:
        if len(self.config_hash) != 64:
            raise ValueError("config_hash must be SHA-256")
        _nonempty(self.config_version, "config_version")


@dataclass(frozen=True, slots=True)
class CheckpointCreatedPayload:
    checkpoint_id: str
    journal_sequence: int
    state_digest: str

    def __post_init__(self) -> None:
        _nonempty(self.checkpoint_id, "checkpoint_id")
        if self.journal_sequence < 0 or len(self.state_digest) != 64:
            raise ValueError("checkpoint sequence and state digest are invalid")


@dataclass(frozen=True, slots=True)
class ReplayStartedPayload:
    run_id: RunId
    from_sequence: int

    def __post_init__(self) -> None:
        if self.from_sequence < 0:
            raise ValueError("replay start sequence must be nonnegative")


@dataclass(frozen=True, slots=True)
class ReplayCompletedPayload:
    run_id: RunId
    final_sequence: int
    state_digest: str

    def __post_init__(self) -> None:
        if self.final_sequence < 0 or len(self.state_digest) != 64:
            raise ValueError("replay completion sequence and digest are invalid")


@dataclass(frozen=True, slots=True)
class ReplayInterruptedPayload:
    run_id: RunId
    last_sequence: int
    reason: str

    def __post_init__(self) -> None:
        if self.last_sequence < 0:
            raise ValueError("last replay sequence must be nonnegative")
        _nonempty(self.reason, "reason")


@dataclass(frozen=True, slots=True)
class RiskStateChangedPayload:
    previous_state: str
    current_state: str
    reason: str

    def __post_init__(self) -> None:
        for name in ("previous_state", "current_state", "reason"):
            _nonempty(getattr(self, name), name)


@dataclass(frozen=True, slots=True)
class EntityReferencePayload:
    """Legacy compatibility payload; new event definitions use category-specific types."""

    entity_id: str
    revision_id: str | None = None
    effective_at_ns: TimestampNs | None = None

    def __post_init__(self) -> None:
        _nonempty(self.entity_id, "entity_id")
        if self.revision_id is not None:
            _nonempty(self.revision_id, "revision_id")
