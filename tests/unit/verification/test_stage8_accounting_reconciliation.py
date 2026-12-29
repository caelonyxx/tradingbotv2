from dataclasses import replace
from decimal import Decimal

import pytest

from momentum_research_lab.domain.enums import LiquidityFlag, OrderSide
from momentum_research_lab.domain.identifiers import FillId, InstrumentId, OrderId, VenueId
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.domain.orders import Fill
from momentum_research_lab.domain.primitives import Currency, Money, Price, Quantity, TimestampNs
from momentum_research_lab.portfolio.account import PortfolioAccount
from momentum_research_lab.portfolio.ledger import PortfolioLedger
from momentum_research_lab.portfolio.nav import calculate_nav
from momentum_research_lab.verification.accounting import (
    ReferenceFill,
    replay_fills_independently,
    value_reference_ledger,
)


def _account() -> PortfolioAccount:
    return PortfolioAccount(
        "stage-8.3-account",
        Currency("USDT"),
        Money(Decimal("10000"), Currency("USDT")),
        TimestampNs(1),
        "a" * 64,
    )


def _identity() -> InstrumentIdentity:
    return InstrumentIdentity(
        InstrumentId("BTC-USDT"),
        VenueId("SPOT"),
        "BTC/USDT",
        Currency("BTC"),
        Currency("USDT"),
        "BTCUSDT",
    )


def _fill(
    fill_id: str,
    side: OrderSide,
    quantity: str,
    price: str,
    fee: str,
    timestamp: int,
) -> Fill:
    return Fill(
        FillId(fill_id),
        OrderId(f"order-{fill_id}"),
        InstrumentId("BTC-USDT"),
        side,
        Quantity(Decimal(quantity)),
        Price(Decimal(price)),
        Decimal(fee),
        Currency("USDT"),
        TimestampNs(timestamp),
        LiquidityFlag.TAKER,
    )


def test_independent_fill_replay_matches_ledger_cash_inventory_fees_and_pnl() -> None:
    fills = (
        _fill("buy-1", OrderSide.BUY, "2", "100", "2", 2),
        _fill("buy-2", OrderSide.BUY, "1", "130", "1", 3),
        _fill("sell-1", OrderSide.SELL, "1.5", "150", "1.5", 4),
    )
    reference_fills = tuple(
        ReferenceFill(
            "BTC-USDT",
            fill.side.value,
            fill.fill_quantity.amount,
            fill.fill_price.amount,
            fill.fee,
        )
        for fill in fills
    )
    expected = replay_fills_independently(Decimal("10000"), reference_fills)

    ledger = PortfolioLedger(_account())
    for fill in fills:
        ledger.apply_fill(
            fill,
            _identity(),
            source_reference="stage-8.3-independent-reference-test",
        )

    actual_position = ledger.position(InstrumentId("BTC-USDT"))
    expected_position = expected.position("BTC-USDT")
    assert actual_position is not None
    assert ledger.state.cash.total == expected.cash
    assert ledger.state.total_fees == expected.total_fees
    assert ledger.state.realized_pnl == expected.realized_pnl
    assert actual_position.quantity == expected_position.quantity
    assert actual_position.cost_basis == expected_position.cost_basis
    assert actual_position.realized_pnl == expected_position.realized_pnl
    assert expected.position("UNKNOWN-ASSET").quantity == 0


def test_independent_mark_to_market_matches_nav_and_pnl_conservation() -> None:
    fills = (
        _fill("mark-buy-1", OrderSide.BUY, "2", "100", "2", 2),
        _fill("mark-buy-2", OrderSide.BUY, "1", "130", "1", 3),
        _fill("mark-sell-1", OrderSide.SELL, "1.5", "150", "1.5", 4),
    )
    expected_ledger = replay_fills_independently(
        Decimal("10000"),
        tuple(
            ReferenceFill(
                "BTC-USDT",
                fill.side.value,
                fill.fill_quantity.amount,
                fill.fill_price.amount,
                fill.fee,
            )
            for fill in fills
        ),
    )
    expected = value_reference_ledger(expected_ledger, (("BTC-USDT", Decimal("140")),))

    ledger = PortfolioLedger(_account())
    for fill in fills:
        ledger.apply_fill(fill, _identity(), source_reference="stage-8.3-nav-test")
    position = ledger.position(InstrumentId("BTC-USDT"))
    assert position is not None
    marked = replace(
        position,
        market_price=Price(Decimal("140")),
        valuation_timestamp_ns=5,
        valuation_status="VALID",
    )
    nav = calculate_nav(ledger.state.cash, (marked,))
    assert nav.inventory_value == expected.inventory_value
    assert nav.nav.amount == expected.nav
    assert marked.unrealized_pnl == expected.unrealized_pnl
    assert ledger.state.realized_pnl + marked.unrealized_pnl == expected.total_pnl


def test_reference_replay_rejects_overdrawn_purchase_and_oversold_inventory() -> None:
    with pytest.raises(ValueError, match="exceeds available cash"):
        replay_fills_independently(
            Decimal("10"),
            (ReferenceFill("BTC-USDT", "BUY", Decimal("1"), Decimal("11"), Decimal(0)),),
        )
    with pytest.raises(ValueError, match="exceeds inventory"):
        replay_fills_independently(
            Decimal("100"),
            (ReferenceFill("BTC-USDT", "SELL", Decimal("1"), Decimal("10"), Decimal(0)),),
        )


def test_reference_valuation_requires_exact_nonzero_inventory_marks() -> None:
    ledger = replay_fills_independently(
        Decimal("100"),
        (ReferenceFill("BTC-USDT", "BUY", Decimal("1"), Decimal("10"), Decimal(0)),),
    )
    with pytest.raises(ValueError, match="cover exactly"):
        value_reference_ledger(ledger, ())
    with pytest.raises(ValueError, match="duplicate"):
        value_reference_ledger(
            ledger,
            (
                ("BTC-USDT", Decimal("11")),
                ("BTC-USDT", Decimal("12")),
            ),
        )
    with pytest.raises(ValueError, match="finite and positive"):
        value_reference_ledger(ledger, (("BTC-USDT", Decimal(0)),))


def test_full_close_allocates_exact_basis_and_needs_no_mark() -> None:
    ledger = replay_fills_independently(
        Decimal("1000"),
        (
            ReferenceFill("BTC-USDT", "BUY", Decimal("3"), Decimal("10"), Decimal("1")),
            ReferenceFill("BTC-USDT", "SELL", Decimal("3"), Decimal("12"), Decimal("2")),
        ),
    )
    position = ledger.position("BTC-USDT")
    assert position.quantity == 0
    assert position.cost_basis == 0
    assert position.realized_pnl == Decimal("3")
    valuation = value_reference_ledger(ledger, ())
    assert valuation.inventory_value == 0
    assert valuation.unrealized_pnl == 0
    assert valuation.total_pnl == valuation.nav - ledger.initial_cash
    assert valuation.total_pnl == ledger.realized_pnl


def test_reference_replay_rejects_sale_fee_above_gross_proceeds() -> None:
    with pytest.raises(ValueError, match="fee exceeds gross"):
        replay_fills_independently(
            Decimal("100"),
            (
                ReferenceFill("BTC-USDT", "BUY", Decimal("1"), Decimal("10"), Decimal(0)),
                ReferenceFill("BTC-USDT", "SELL", Decimal("1"), Decimal("1"), Decimal("2")),
            ),
        )


@pytest.mark.parametrize(
    ("instrument_id", "side", "quantity", "price", "fee", "message"),
    [
        ("", "BUY", Decimal("1"), Decimal("1"), Decimal(0), "identity"),
        ("BTC-USDT", "HOLD", Decimal("1"), Decimal("1"), Decimal(0), "side"),
        ("BTC-USDT", "BUY", Decimal("NaN"), Decimal("1"), Decimal(0), "finite"),
        ("BTC-USDT", "BUY", Decimal("-1"), Decimal("1"), Decimal(0), "positive"),
        ("BTC-USDT", "BUY", Decimal("1"), Decimal("1"), Decimal("-1"), "positive"),
    ],
)
def test_reference_fill_rejects_malformed_primitive_facts(
    instrument_id: str,
    side: str,
    quantity: Decimal,
    price: Decimal,
    fee: Decimal,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        ReferenceFill(instrument_id, side, quantity, price, fee)


@pytest.mark.parametrize("initial_cash", [Decimal("-1"), Decimal("NaN")])
def test_reference_replay_rejects_invalid_initial_cash(initial_cash: Decimal) -> None:
    with pytest.raises(ValueError, match="initial cash"):
        replay_fills_independently(initial_cash, ())
