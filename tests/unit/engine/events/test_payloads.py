from decimal import Decimal

import pytest

from momentum_research_lab.domain.enums import InstrumentStatus, OrderSide, OrderType
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    InstrumentId,
    OrderId,
    SourceId,
    StrategyId,
)
from momentum_research_lab.domain.primitives import Price, Quantity, TimestampNs
from momentum_research_lab.engine.events.payloads import (
    BarClosePayload,
    BarOpenPayload,
    BookDeltaPayload,
    BookLevel,
    BookSnapshotPayload,
    DataGapPayload,
    InstrumentStatusChangedPayload,
    MarketDataReferencePayload,
    OrderCreatedPayload,
    TargetPortfolioProposedPayload,
    TradePayload,
)


SOURCE = SourceId("binance-spot")
INSTRUMENT = InstrumentId("BINANCE:BTCUSDT")


def reference(event_kind: str = "BAR_CLOSE") -> MarketDataReferencePayload:
    return MarketDataReferencePayload(
        dataset_id=DatasetId("bars"),
        dataset_revision_id=DatasetRevisionId("bars-r1"),
        instrument_id=INSTRUMENT,
        source_id=SOURCE,
        source_record_id="BTCUSDT:1d:100",
        source_revision_id="source-r1",
        interval="1d",
        event_kind=event_kind,
        valid_from_ns=TimestampNs(100),
        valid_to_ns=TimestampNs(200),
    )


def test_bar_open_payload_contains_only_open_price_and_reference() -> None:
    payload = BarOpenPayload(reference("BAR_OPEN"), Price(Decimal("100")))
    assert payload.open_price == Price(Decimal("100"))


def test_bar_close_payload_validates_ohlc_relationships() -> None:
    valid = BarClosePayload(
        reference(),
        Price(Decimal("100")),
        Price(Decimal("110")),
        Price(Decimal("90")),
        Price(Decimal("105")),
        Decimal("10"),
        Decimal("1050"),
    )
    assert valid.high_price.amount == Decimal("110")
    with pytest.raises(ValueError, match="high must contain"):
        BarClosePayload(
            reference(),
            Price(Decimal("100")),
            Price(Decimal("99")),
            Price(Decimal("90")),
            Price(Decimal("105")),
            Decimal("10"),
            Decimal("1050"),
        )


def test_trade_payload_rejects_nonpositive_price_or_quantity() -> None:
    with pytest.raises(ValueError, match="must be positive"):
        TradePayload(
            reference("TRADE"),
            "trade-1",
            Price(Decimal("0")),
            Quantity(Decimal("1")),
        )


def test_book_snapshot_requires_sorted_uncrossed_levels() -> None:
    bid = BookLevel(Price(Decimal("100")), Quantity(Decimal("2")))
    ask = BookLevel(Price(Decimal("101")), Quantity(Decimal("3")))
    snapshot = BookSnapshotPayload(reference("BOOK_SNAPSHOT"), 10, (bid,), (ask,))
    assert snapshot.sequence == 10
    crossed = BookLevel(Price(Decimal("99")), Quantity(Decimal("1")))
    with pytest.raises(ValueError, match="uncrossed"):
        BookSnapshotPayload(reference("BOOK_SNAPSHOT"), 11, (bid,), (crossed,))


def test_book_delta_requires_contiguous_sequence_range() -> None:
    level = BookLevel(Price(Decimal("100")), Quantity(Decimal("1")))
    with pytest.raises(ValueError, match="follow previous"):
        BookDeltaPayload(reference("BOOK_DELTA"), 12, 12, 10, (level,), ())


def test_target_portfolio_rejects_overallocated_or_duplicate_weights() -> None:
    with pytest.raises(ValueError, match="sum to at most one"):
        TargetPortfolioProposedPayload(
            "proposal-1",
            ((INSTRUMENT, Decimal("0.7")), (InstrumentId("BINANCE:ETHUSDT"), Decimal("0.4"))),
        )
    with pytest.raises(ValueError, match="duplicate instruments"):
        TargetPortfolioProposedPayload(
            "proposal-2",
            ((INSTRUMENT, Decimal("0.4")), (INSTRUMENT, Decimal("0.3"))),
        )


def test_limit_order_requires_a_positive_price_limit() -> None:
    with pytest.raises(ValueError, match="requires a price limit"):
        OrderCreatedPayload(
            OrderId("order-1"),
            INSTRUMENT,
            OrderSide.BUY,
            OrderType.LIMIT,
            Quantity(Decimal("1")),
            TimestampNs(100),
            StrategyId("momentum"),
        )


def test_instrument_status_change_validity_is_half_open_and_ordered() -> None:
    with pytest.raises(ValueError, match="must follow"):
        InstrumentStatusChangedPayload(
            INSTRUMENT,
            InstrumentStatus.DELISTED,
            TimestampNs(200),
            TimestampNs(200),
            "source-revision-1",
        )


def test_data_gap_counts_are_nonnegative_and_consistent() -> None:
    with pytest.raises(ValueError, match="cannot exceed"):
        DataGapPayload(
            SOURCE,
            INSTRUMENT,
            TimestampNs(100),
            TimestampNs(200),
            1,
            2,
        )
