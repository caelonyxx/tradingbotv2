from dataclasses import replace
from decimal import Decimal

import pytest

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.identifiers import FillId, InstrumentId, OrderId, VenueId
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.domain.orders import Fill
from momentum_research_lab.domain.primitives import Currency, Money, Price, Quantity, TimestampNs
from momentum_research_lab.portfolio.account import PortfolioAccount
from momentum_research_lab.portfolio.cost_basis import purchase_cost_basis, sale_cost_basis
from momentum_research_lab.portfolio.errors import (
    DuplicateTransactionError,
    InsufficientCashError,
    InsufficientInventoryError,
    ValuationError,
)
from momentum_research_lab.portfolio.ledger import LedgerState, PortfolioLedger
from momentum_research_lab.portfolio.reconciliation import reconcile
from momentum_research_lab.portfolio.snapshots import build_snapshot, to_domain_snapshot
from momentum_research_lab.portfolio.transactions import TransactionType
from momentum_research_lab.portfolio.valuation import ValuationMark, ValuationMode

USDT = Currency("USDT")
BTC = Currency("BTC")
IID = InstrumentId("BINANCE:BTCUSDT")
IDENTITY = InstrumentIdentity(IID, VenueId("binance_spot"), "BTC/USDT", BTC, USDT, "BTCUSDT")


def account() -> PortfolioAccount:
    return PortfolioAccount(
        "paper-1", USDT, Money(Decimal("10000"), USDT), TimestampNs(1), "a" * 64
    )


def fill(fill_id: str, side: OrderSide, quantity: str, price: str, fee: str, ts: int) -> Fill:
    return Fill(
        FillId(fill_id),
        OrderId("order-1"),
        IID,
        side,
        Quantity(Decimal(quantity)),
        Price(Decimal(price)),
        Decimal(fee),
        USDT,
        TimestampNs(ts),
    )


def test_initial_capital_and_initial_nav() -> None:
    ledger = PortfolioLedger(account())
    assert ledger.available_cash.amount == Decimal("10000")
    assert ledger.total_cash.amount == Decimal("10000")
    assert ledger.state.cash.reserved == 0
    assert ledger.state.ledger_sequence == 1
    assert len(ledger.journal.transactions) == 1
    snapshot = build_snapshot(account(), ledger.state, TimestampNs(2), {})
    assert snapshot.nav.amount == Decimal("10000")
    assert snapshot.inventory_value == 0


def test_purchase_average_cost_fee_and_strict_nav_reconciliation() -> None:
    ledger = PortfolioLedger(account())
    ledger.apply_fill(
        fill("buy-1", OrderSide.BUY, "1", "100", "1", 10),
        IDENTITY,
        source_reference="fixture:buy-1",
    )
    ledger.apply_fill(
        fill("buy-2", OrderSide.BUY, "1", "110", "1.1", 11),
        IDENTITY,
        source_reference="fixture:buy-2",
    )
    position = ledger.position(IID)
    assert position is not None
    assert position.quantity == Decimal("2")
    assert position.cost_basis == Decimal("212.1")
    assert position.average_entry_cost == Decimal("106.05")
    assert ledger.available_cash.amount == Decimal("9787.9")
    snapshot = build_snapshot(
        account(),
        ledger.state,
        TimestampNs(12),
        {IID: ValuationMark(Price(Decimal("120")), TimestampNs(12), "fixture:mark")},
    )
    assert snapshot.nav.amount == Decimal("10027.9")
    assert snapshot.unrealized_pnl == Decimal("27.9")
    assert snapshot.total_fees == Decimal("2.1")
    assert reconcile(account(), ledger.state, snapshot, ledger.journal).passed


def test_partial_sale_and_full_liquidation() -> None:
    ledger = PortfolioLedger(account())
    ledger.apply_fill(
        fill("buy", OrderSide.BUY, "2", "100", "2", 10),
        IDENTITY,
        source_reference="fixture:buy",
    )
    ledger.apply_fill(
        fill("sell-part", OrderSide.SELL, "1", "120", "1.2", 11),
        IDENTITY,
        source_reference="fixture:sell",
    )
    position = ledger.position(IID)
    assert position is not None
    assert position.quantity == Decimal("1")
    assert position.cost_basis == Decimal("101")
    assert position.realized_pnl == Decimal("17.8")
    ledger.apply_fill(
        fill("sell-rest", OrderSide.SELL, "1", "90", "0.9", 12),
        IDENTITY,
        source_reference="fixture:sell-rest",
    )
    position = ledger.position(IID)
    assert position is not None
    assert position.quantity == 0
    assert position.cost_basis == 0
    assert position.average_entry_cost is None
    assert ledger.state.realized_pnl == Decimal("5.9")


def test_duplicate_fill_is_rejected_without_mutation() -> None:
    ledger = PortfolioLedger(account())
    item = fill("dup", OrderSide.BUY, "1", "10", "0.1", 10)
    ledger.apply_fill(item, IDENTITY, source_reference="fixture:dup")
    before = ledger.state
    with pytest.raises(DuplicateTransactionError):
        ledger.apply_fill(item, IDENTITY, source_reference="fixture:dup")
    assert ledger.state == before
    conflict = fill("dup", OrderSide.BUY, "1", "11", "0.1", 10)
    with pytest.raises(DuplicateTransactionError):
        ledger.apply_fill(conflict, IDENTITY, source_reference="fixture:dup")
    assert ledger.state == before


def test_insufficient_cash_and_inventory_fail_without_mutation() -> None:
    ledger = PortfolioLedger(account())
    with pytest.raises(InsufficientCashError):
        ledger.apply_fill(
            fill("too-big", OrderSide.BUY, "1000", "100", "0", 10),
            IDENTITY,
            source_reference="fixture",
        )
    assert ledger.state.ledger_sequence == 1
    with pytest.raises(InsufficientInventoryError):
        ledger.apply_fill(
            fill("no-inventory", OrderSide.SELL, "1", "100", "0", 10),
            IDENTITY,
            source_reference="fixture",
        )
    assert ledger.state.ledger_sequence == 1


def test_cost_basis_functions_and_strict_missing_mark() -> None:
    bought = purchase_cost_basis(
        Decimal("0"), Decimal("0"), Decimal("2"), Decimal("10"), Decimal("1")
    )
    assert bought.cost_basis == Decimal("21")
    sold = sale_cost_basis(
        bought.quantity, bought.cost_basis, Decimal("1"), Decimal("12"), Decimal("0.5")
    )
    assert sold.cost_basis == Decimal("10.5")
    assert sold.realized_pnl_delta == Decimal("1")
    ledger = PortfolioLedger(account())
    ledger.apply_fill(
        fill("buy", OrderSide.BUY, "1", "10", "0", 10),
        IDENTITY,
        source_reference="fixture",
    )
    with pytest.raises(ValuationError):
        build_snapshot(account(), ledger.state, TimestampNs(12), {})


def test_indicative_last_known_mark_is_explicit() -> None:
    ledger = PortfolioLedger(account())
    ledger.apply_fill(
        fill("buy", OrderSide.BUY, "1", "10", "0", 10),
        IDENTITY,
        source_reference="fixture",
    )
    first = build_snapshot(
        account(),
        ledger.state,
        TimestampNs(11),
        {IID: ValuationMark(Price(Decimal("12")), TimestampNs(11), "fixture:mark")},
    )
    marked_state = ledger.state
    position = replace(
        marked_state.positions[0],
        market_price=Price(Decimal("12")),
        valuation_timestamp_ns=11,
        valuation_status="VALID",
    )
    stale_state = LedgerState(
        marked_state.cash,
        (position,),
        marked_state.realized_pnl,
        marked_state.total_fees,
        marked_state.ledger_sequence,
        marked_state.applied_fills,
    )
    stale = build_snapshot(
        account(),
        stale_state,
        TimestampNs(20),
        {},
        mode=ValuationMode.LAST_KNOWN_INDICATIVE,
    )
    assert stale.valuation_status == "STALE_INDICATIVE"
    assert stale.positions[0].valuation_timestamp_ns == 11
    assert first.nav.amount == Decimal("10002")


def test_ledger_checkpoint_restores_exact_state_and_journal() -> None:
    ledger = PortfolioLedger(account())
    ledger.apply_fill(
        fill("checkpoint-buy", OrderSide.BUY, "1", "25", "0.25", 10),
        IDENTITY,
        source_reference="fixture:checkpoint",
    )
    checkpoint = ledger.checkpoint()
    restored = PortfolioLedger.restore(account(), checkpoint)
    assert restored.state == ledger.state
    assert restored.journal.transactions == ledger.journal.transactions
    assert restored.available_cash == ledger.available_cash
    with pytest.raises(DuplicateTransactionError):
        restored.apply_fill(
            fill("checkpoint-buy", OrderSide.BUY, "1", "25", "0.25", 10),
            IDENTITY,
            source_reference="fixture:checkpoint",
        )


def test_cash_reservation_conserves_total_cash_and_adapts_snapshot() -> None:
    ledger = PortfolioLedger(account())
    ledger.reserve_cash(
        Decimal("250"),
        TimestampNs(2),
        source_reference="test",
        idempotency_key="reserve-1",
    )
    assert ledger.state.cash.available == Decimal("9750")
    assert ledger.state.cash.reserved == Decimal("250")
    assert ledger.state.cash.total == Decimal("10000")
    ledger.release_reserved_cash(
        Decimal("100"),
        TimestampNs(3),
        source_reference="test",
        idempotency_key="release-1",
    )
    assert ledger.state.cash.available == Decimal("9850")
    assert ledger.state.cash.reserved == Decimal("150")
    snapshot = build_snapshot(account(), ledger.state, TimestampNs(4), {})
    domain_snapshot = to_domain_snapshot(snapshot)
    assert domain_snapshot.net_asset_value.amount == Decimal("10000")
    assert domain_snapshot.cash_balances[0].reserved_amount.amount == Decimal("150")


def test_zero_nav_does_not_report_exposure_percentages() -> None:
    from momentum_research_lab.portfolio.cash import CashState

    empty_state = LedgerState(CashState(USDT, Decimal(0)), (), Decimal(0), Decimal(0), 0, ())
    snapshot = build_snapshot(account(), empty_state, TimestampNs(5), {})
    assert snapshot.nav.amount == 0
    assert snapshot.gross_exposure is None
    assert snapshot.net_exposure is None
    assert snapshot.cash_exposure is None


def test_correction_is_append_only_and_reconciles() -> None:
    ledger = PortfolioLedger(account())
    original = ledger.journal.transactions[0]
    correction = ledger.apply_correction(
        original.transaction_id,
        reason="reverse erroneous cash credit",
        operator_source="research-test-operator",
        timestamp_ns=TimestampNs(2),
        idempotency_key="correction-1",
        cash_delta=Decimal("-10"),
        realized_pnl_delta=Decimal("-10"),
    )
    assert correction.transaction_type.value == "CORRECTION"
    assert correction.correction_of_transaction_id == original.transaction_id
    assert correction.correction_reason == "reverse erroneous cash credit"
    assert ledger.available_cash.amount == Decimal("9990")
    snapshot = build_snapshot(account(), ledger.state, TimestampNs(3), {})
    assert reconcile(account(), ledger.state, snapshot, ledger.journal).passed


def test_correction_rejects_unknown_reference_and_negative_cash() -> None:
    ledger = PortfolioLedger(account())
    with pytest.raises(ValueError, match="unknown original"):
        ledger.apply_correction(
            "f" * 64,
            reason="unknown original",
            operator_source="test",
            timestamp_ns=TimestampNs(2),
            idempotency_key="correction-missing",
        )
    original = ledger.journal.transactions[0]
    with pytest.raises(InsufficientCashError):
        ledger.apply_correction(
            original.transaction_id,
            reason="invalid cash correction",
            operator_source="test",
            timestamp_ns=TimestampNs(2),
            idempotency_key="correction-negative",
            cash_delta=Decimal("-10001"),
        )
    assert ledger.state.ledger_sequence == 1


def test_valuation_update_is_journaled_without_financial_mutation() -> None:
    ledger = PortfolioLedger(account())
    before_cash = ledger.total_cash
    transaction = ledger.record_valuation_update(
        TimestampNs(2),
        source_reference="fixture:valuation-close",
        idempotency_key="valuation-close-2",
        event_id="event-close-2",
    )
    assert transaction.transaction_type is TransactionType.VALUATION_UPDATE
    assert transaction.event_id == "event-close-2"
    assert ledger.total_cash == before_cash
    assert ledger.state.ledger_sequence == 2
    snapshot = build_snapshot(account(), ledger.state, TimestampNs(3), {})
    assert reconcile(account(), ledger.state, snapshot, ledger.journal).passed
