from decimal import Decimal

import pytest

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.identifiers import FillId, InstrumentId, OrderId, VenueId
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.domain.orders import Fill
from momentum_research_lab.domain.primitives import Currency, Money, Price, Quantity, TimestampNs
from momentum_research_lab.portfolio.account import PortfolioAccount
from momentum_research_lab.portfolio.journal import LedgerJournal
from momentum_research_lab.portfolio.ledger import PortfolioLedger

USDT = Currency("USDT")
IID = InstrumentId("BINANCE:BTCUSDT")
IDENTITY = InstrumentIdentity(
    IID, VenueId("binance_spot"), "BTC/USDT", Currency("BTC"), USDT, "BTCUSDT"
)


def make_account() -> PortfolioAccount:
    return PortfolioAccount(
        "persistent-paper",
        USDT,
        Money(Decimal("10000"), USDT),
        TimestampNs(1),
        "b" * 64,
    )


def test_file_journal_reopens_with_exact_hash_chain(tmp_path) -> None:
    path = tmp_path / "account-ledger.jsonl"
    journal = LedgerJournal(path)
    ledger = PortfolioLedger(make_account(), journal=journal)
    fill = Fill(
        FillId("persisted-fill"),
        OrderId("persisted-order"),
        IID,
        OrderSide.BUY,
        Quantity(Decimal("2")),
        Price(Decimal("10")),
        Decimal("0.2"),
        USDT,
        TimestampNs(10),
    )
    ledger.apply_fill(fill, IDENTITY, source_reference="fixture:persistence")

    reopened = LedgerJournal(path)
    assert reopened.transactions == journal.transactions
    assert reopened.last_hash == journal.last_hash
    assert path.read_bytes().endswith(b"\n")


def test_file_journal_rejects_incomplete_trailing_record(tmp_path) -> None:
    path = tmp_path / "broken-ledger.jsonl"
    path.write_bytes(b'{"partial":')
    with pytest.raises(ValueError, match="incomplete trailing record"):
        LedgerJournal(path)


def test_file_journal_detects_external_writer_change(tmp_path) -> None:
    path = tmp_path / "shared-ledger.jsonl"
    first = LedgerJournal(path)
    ledger = PortfolioLedger(make_account(), journal=first)
    second = LedgerJournal(path)
    assert second.transactions == first.transactions
    fill = Fill(
        FillId("shared-fill"),
        OrderId("shared-order"),
        IID,
        OrderSide.BUY,
        Quantity(Decimal("1")),
        Price(Decimal("10")),
        Decimal("0"),
        USDT,
        TimestampNs(10),
    )
    ledger.apply_fill(fill, IDENTITY, source_reference="fixture:shared")
    with pytest.raises(ValueError, match="changed outside this writer"):
        second.append(ledger.journal.transactions[-1])


def test_checkpoint_restores_against_reopened_durable_journal(tmp_path) -> None:
    path = tmp_path / "checkpoint-ledger.jsonl"
    account = make_account()
    ledger = PortfolioLedger(account, journal=LedgerJournal(path))
    checkpoint = ledger.checkpoint()
    reopened = LedgerJournal(path)
    restored = PortfolioLedger.restore(account, checkpoint, journal=reopened)
    assert restored.state == ledger.state
    assert restored.journal.transactions == ledger.journal.transactions
