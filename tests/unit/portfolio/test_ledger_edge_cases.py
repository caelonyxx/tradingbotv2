from dataclasses import replace
from decimal import Decimal

import pytest

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.identifiers import FillId, InstrumentId, OrderId, VenueId
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.domain.orders import Fill
from momentum_research_lab.domain.primitives import Currency, Money, Price, Quantity, TimestampNs
from momentum_research_lab.portfolio.account import AccountStatus, PortfolioAccount
from momentum_research_lab.portfolio.cash import CashState
from momentum_research_lab.portfolio.errors import InsufficientCashError, ReconciliationError
from momentum_research_lab.portfolio.journal import LedgerJournalSnapshot
from momentum_research_lab.portfolio.ledger import LedgerCheckpoint, LedgerState, PortfolioLedger
from momentum_research_lab.portfolio.positions import PositionState
from momentum_research_lab.portfolio.snapshots import build_snapshot
from momentum_research_lab.portfolio.valuation import ValuationMark

USDT = Currency("USDT")
BTC = Currency("BTC")
IID = InstrumentId("BINANCE:BTCUSDT")
IDENTITY = InstrumentIdentity(IID, VenueId("binance_spot"), "BTC/USDT", BTC, USDT, "BTCUSDT")


def make_account(
    account_id: str = "edge-paper", status: AccountStatus = AccountStatus.ACTIVE
) -> PortfolioAccount:
    return PortfolioAccount(
        account_id,
        USDT,
        Money(Decimal("10000"), USDT),
        TimestampNs(1),
        "c" * 64,
        status=status,
    )


def make_fill(
    fill_id: str = "edge-fill",
    side: OrderSide | str = OrderSide.BUY,
    quantity: str = "1",
    price: str = "10",
    fee: str = "0",
    fee_currency: Currency = USDT,
) -> Fill:
    return Fill(
        FillId(fill_id),
        OrderId("edge-order"),
        IID,
        side,
        Quantity(Decimal(quantity)),
        Price(Decimal(price)),
        Decimal(fee),
        fee_currency,
        TimestampNs(10),
    )


def test_ledger_state_rejects_non_decimal_nonfinite_and_negative_values() -> None:
    cash = CashState(USDT, Decimal("100"))
    with pytest.raises(TypeError):
        LedgerState(cash, (), 0.0, Decimal(0), 0, ())
    with pytest.raises(ValueError):
        LedgerState(cash, (), Decimal("NaN"), Decimal(0), 0, ())
    with pytest.raises(ValueError):
        LedgerState(cash, (), Decimal(0), Decimal("-1"), 0, ())
    with pytest.raises(ValueError):
        LedgerState(cash, (), Decimal(0), Decimal(0), -1, ())
    with pytest.raises(ValueError):
        LedgerState(cash, (), Decimal(0), Decimal(0), 0, (("x", "a"), ("x", "b")))


def test_ledger_state_rejects_duplicate_or_noncanonical_positions() -> None:
    first = PositionState(IID, IDENTITY.venue_id, BTC, USDT)
    other_id = InstrumentId("BINANCE:ETHUSDT")
    second = PositionState(other_id, IDENTITY.venue_id, Currency("ETH"), USDT)
    cash = CashState(USDT, Decimal("100"))
    with pytest.raises(ValueError):
        LedgerState(cash, (first, first), Decimal(0), Decimal(0), 0, ())
    with pytest.raises(ValueError):
        LedgerState(cash, (second, first), Decimal(0), Decimal(0), 0, ())


def test_nonempty_journal_requires_explicit_checkpoint() -> None:
    original = PortfolioLedger(make_account())
    with pytest.raises(ValueError, match="explicit state snapshot"):
        PortfolioLedger(make_account(), journal=original.journal)


def test_restore_rejects_invalid_checkpoint_contracts() -> None:
    account = make_account()
    ledger = PortfolioLedger(account)
    checkpoint = ledger.checkpoint()
    with pytest.raises(ValueError, match="checkpoint version"):
        PortfolioLedger.restore(account, replace(checkpoint, schema_version=2))
    with pytest.raises(ValueError, match="account/configuration"):
        PortfolioLedger.restore(make_account("other"), checkpoint)
    bad_sequence = replace(checkpoint, state=replace(checkpoint.state, ledger_sequence=2))
    with pytest.raises(ValueError, match="sequence"):
        PortfolioLedger.restore(account, bad_sequence)
    empty_journal = LedgerJournalSnapshot(1, ())
    with pytest.raises(ValueError, match="cannot be empty"):
        PortfolioLedger.restore(
            account,
            LedgerCheckpoint(
                1,
                account.account_id,
                account.configuration_hash,
                checkpoint.state,
                empty_journal,
            ),
        )
    bad_digest = replace(checkpoint, state=replace(checkpoint.state, realized_pnl=Decimal("1")))
    with pytest.raises(ValueError, match="state digest"):
        PortfolioLedger.restore(account, bad_digest)
    foreign = PortfolioLedger(make_account("foreign"))
    foreign_checkpoint = LedgerCheckpoint(
        1,
        account.account_id,
        account.configuration_hash,
        foreign.state,
        foreign.journal.snapshot(),
    )
    with pytest.raises(ValueError, match="another account"):
        PortfolioLedger.restore(account, foreign_checkpoint)


def test_reservation_and_release_reject_invalid_amounts() -> None:
    ledger = PortfolioLedger(make_account())
    with pytest.raises(ValueError, match="reservation must be finite and positive"):
        ledger.reserve_cash(
            Decimal(0), TimestampNs(2), source_reference="test", idempotency_key="r0"
        )
    with pytest.raises(InsufficientCashError):
        ledger.reserve_cash(
            Decimal("10001"), TimestampNs(2), source_reference="test", idempotency_key="r1"
        )
    with pytest.raises(ValueError, match="release must be finite and positive"):
        ledger.release_reserved_cash(
            Decimal(0), TimestampNs(2), source_reference="test", idempotency_key="u0"
        )
    with pytest.raises(ValueError, match="exceeds reserved"):
        ledger.release_reserved_cash(
            Decimal("1"), TimestampNs(2), source_reference="test", idempotency_key="u1"
        )


def test_correction_rejects_invalid_metadata_and_position_deltas() -> None:
    ledger = PortfolioLedger(make_account())
    original = ledger.journal.transactions[0].transaction_id
    base = {
        "original_transaction_id": original,
        "timestamp_ns": TimestampNs(2),
        "idempotency_key": "correction-edge",
    }
    with pytest.raises(ValueError, match="reason and operator"):
        ledger.apply_correction(**base, reason="", operator_source="test")
    with pytest.raises(ValueError, match="reason and operator"):
        ledger.apply_correction(**base, reason="reason", operator_source="")
    with pytest.raises(ValueError, match="finite"):
        ledger.apply_correction(
            **base, reason="reason", operator_source="test", cash_delta=Decimal("NaN")
        )
    with pytest.raises(ValueError, match="requires canonical"):
        ledger.apply_correction(
            **base, reason="reason", operator_source="test", quantity_delta=Decimal("1")
        )
    wrong_quote = InstrumentIdentity(IID, IDENTITY.venue_id, "BTC/USDT", USDT, BTC, "BTCUSDT")
    with pytest.raises(ValueError, match="quote currency"):
        ledger.apply_correction(
            **base,
            reason="reason",
            operator_source="test",
            identity=wrong_quote,
        )
    with pytest.raises(ValueError, match="negative inventory"):
        ledger.apply_correction(
            **base,
            reason="reason",
            operator_source="test",
            identity=IDENTITY,
            quantity_delta=Decimal("-1"),
        )
    with pytest.raises(ValueError, match="negative inventory"):
        ledger.apply_correction(
            **base,
            reason="reason",
            operator_source="test",
            identity=IDENTITY,
            cost_basis_delta=Decimal("-1"),
        )
    with pytest.raises(ValueError, match="zero corrected inventory"):
        ledger.apply_correction(
            **base,
            reason="reason",
            operator_source="test",
            identity=IDENTITY,
            cost_basis_delta=Decimal("1"),
        )


def test_fill_rejects_closed_account_identity_and_fee_currency() -> None:
    closed = PortfolioLedger(make_account(status=AccountStatus.CLOSED))
    with pytest.raises(ValueError, match="not active"):
        closed.apply_fill(make_fill(), IDENTITY, source_reference="fixture")
    ledger = PortfolioLedger(make_account())
    wrong_instrument = InstrumentIdentity(
        InstrumentId("BINANCE:ETHUSDT"),
        VenueId("binance_spot"),
        "ETH/USDT",
        Currency("ETH"),
        USDT,
        "ETHUSDT",
    )
    with pytest.raises(ValueError, match="do not match"):
        ledger.apply_fill(make_fill(), wrong_instrument, source_reference="fixture")
    wrong_quote = InstrumentIdentity(IID, VenueId("binance_spot"), "BTC/USDT", USDT, BTC, "BTCUSDT")
    with pytest.raises(ValueError, match="quote currency"):
        ledger.apply_fill(make_fill(), wrong_quote, source_reference="fixture")
    with pytest.raises(ValueError, match="commission currency"):
        ledger.apply_fill(make_fill(fee_currency=BTC), IDENTITY, source_reference="fixture")


def test_fill_rejects_changed_identity_and_fee_above_sale_proceeds() -> None:
    ledger = PortfolioLedger(make_account())
    ledger.apply_fill(make_fill(), IDENTITY, source_reference="fixture:buy")
    changed = InstrumentIdentity(IID, VenueId("other-venue"), "BTC/USDT", BTC, USDT, "BTCUSDT")
    with pytest.raises(ValueError, match="identity changed"):
        ledger.apply_fill(make_fill("changed"), changed, source_reference="fixture")
    with pytest.raises(ValueError, match="commission exceeds"):
        ledger.apply_fill(
            make_fill("oversized-fee", OrderSide.SELL, fee="20"),
            IDENTITY,
            source_reference="fixture",
        )


def test_fill_rejects_unsupported_side() -> None:
    ledger = PortfolioLedger(make_account())
    with pytest.raises(ValueError, match="unsupported order side"):
        ledger.apply_fill(make_fill(side="HOLD"), IDENTITY, source_reference="fixture")


def test_position_correction_updates_inventory_and_cost_basis() -> None:
    ledger = PortfolioLedger(make_account())
    original = ledger.journal.transactions[0].transaction_id
    ledger.apply_correction(
        original,
        reason="restore omitted inventory",
        operator_source="test-operator",
        timestamp_ns=TimestampNs(2),
        idempotency_key="position-correction",
        cash_delta=Decimal("-10"),
        identity=IDENTITY,
        quantity_delta=Decimal("1"),
        cost_basis_delta=Decimal("10"),
    )
    position = ledger.position(IID)
    assert position is not None
    assert position.quantity == Decimal("1")
    assert position.cost_basis == Decimal("10")
    snapshot = build_snapshot(
        make_account(),
        ledger.state,
        TimestampNs(3),
        {IID: ValuationMark(Price(Decimal("10")), TimestampNs(3), "fixture:correction")},
    )
    assert snapshot.nav.amount == Decimal("10000")


def test_internal_journal_verifier_rejects_every_conservation_mismatch() -> None:
    ledger = PortfolioLedger(make_account())
    initial = ledger.journal.transactions[0]
    base_state = ledger.state

    with pytest.raises(ReconciliationError, match="sequence"):
        ledger._verify_state_against_journal(base_state, ())

    wrong_cash = replace(
        base_state,
        cash=CashState(USDT, Decimal("9999")),
    )
    with pytest.raises(ReconciliationError, match="cash balance"):
        ledger._verify_state_against_journal(wrong_cash, (initial,))

    position = PositionState(IID, IDENTITY.venue_id, BTC, USDT, Decimal("1"))
    wrong_inventory = replace(base_state, positions=(position,))
    with pytest.raises(ReconciliationError, match="inventory"):
        ledger._verify_state_against_journal(wrong_inventory, (initial,))

    inventory_record = replace(
        initial,
        instrument_id=str(IID),
        quantity_delta=Decimal("1"),
        cost_basis_delta=Decimal(0),
    )
    wrong_basis = replace(
        base_state,
        positions=(replace(position, cost_basis=Decimal("10")),),
    )
    with pytest.raises(ReconciliationError, match="cost basis"):
        ledger._verify_state_against_journal(wrong_basis, (inventory_record,))

    with pytest.raises(ReconciliationError, match="orphan inventory"):
        ledger._verify_state_against_journal(base_state, (inventory_record,))

    basis_only_record = replace(
        initial,
        instrument_id=str(IID),
        quantity_delta=Decimal(0),
        cost_basis_delta=Decimal("1"),
    )
    with pytest.raises(ReconciliationError, match="orphan cost-basis"):
        ledger._verify_state_against_journal(base_state, (basis_only_record,))

    wrong_fees = replace(base_state, total_fees=Decimal("1"))
    with pytest.raises(ReconciliationError, match="fees"):
        ledger._verify_state_against_journal(wrong_fees, (initial,))

    wrong_realized = replace(base_state, realized_pnl=Decimal("1"))
    with pytest.raises(ReconciliationError, match="realized PnL"):
        ledger._verify_state_against_journal(wrong_realized, (initial,))
