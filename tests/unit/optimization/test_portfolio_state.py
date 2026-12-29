"""Tests for immutable Stage 6 account snapshot adaptation."""

from decimal import Decimal

import pytest

from momentum_research_lab.domain.identifiers import InstrumentId, VenueId
from momentum_research_lab.domain.primitives import Currency, Money, Price, TimestampNs
from momentum_research_lab.optimization.portfolio_state import PortfolioState
from momentum_research_lab.portfolio.cash import CashState
from momentum_research_lab.portfolio.positions import PositionState
from momentum_research_lab.portfolio.snapshots import AccountSnapshot

A = InstrumentId("BTCUSDT")
USDT = Currency("USDT")
BTC = Currency("BTC")
NOW = TimestampNs(1_000)
HASH = "a" * 64
DEFAULT_PRICE = Price(Decimal("100"))
DEFAULT_NAV = Money(Decimal("1200"), USDT)


def position(
    instrument_id: InstrumentId = A,
    *,
    quantity: Decimal = Decimal("1"),
    quote_currency: Currency = USDT,
    market_price: Price | None = DEFAULT_PRICE,
    valuation_status: str = "VALID",
) -> PositionState:
    return PositionState(
        instrument_id,
        VenueId("BINANCE"),
        BTC,
        quote_currency,
        quantity,
        Decimal("90") if quantity else Decimal(0),
        Decimal(0),
        market_price,
        NOW.value if market_price is not None else None,
        valuation_status,
    )


def snapshot(
    positions: tuple[PositionState, ...] | None = None,
    *,
    valuation_status: str = "VALID",
    nav: Money = DEFAULT_NAV,
    timestamp: TimestampNs = NOW,
) -> AccountSnapshot:
    return AccountSnapshot(
        "paper-account",
        timestamp,
        CashState(USDT, Decimal("1000"), Decimal("100")),
        (position(),) if positions is None else positions,
        nav,
        Decimal("100"),
        Decimal(0),
        Decimal("10"),
        Decimal(0),
        Decimal("0.0909090909090909090909090909"),
        Decimal("0.0909090909090909090909090909"),
        Decimal("1"),
        valuation_status,
        5,
        HASH,
        (HASH,),
    )


def test_account_snapshot_adapter_preserves_nav_cash_and_current_weights() -> None:
    state = PortfolioState.from_account_snapshot(snapshot(), decision_timestamp=NOW)
    assert state.portfolio_id == "paper-account"
    assert state.nav == Money(Decimal("1200"), USDT)
    assert state.available_cash == Money(Decimal("1000"), USDT)
    assert state.reserved_cash == Money(Decimal("100"), USDT)
    assert state.current_weights[0].instrument_id == A
    assert float(state.current_weights[0].weight) == pytest.approx(100 / 1200)
    assert state.ledger_sequence == 5
    assert state.configuration_hash == HASH
    assert state.dataset_revision_references == (HASH,)
    assert len(state.snapshot_id) == 64


def test_zero_quantity_positions_are_not_treated_as_missing_valuations() -> None:
    zero = position(
        quantity=Decimal(0),
        market_price=None,
        valuation_status="ZERO_POSITION",
    )
    state = PortfolioState.from_account_snapshot(
        snapshot((zero,)), decision_timestamp=NOW
    )
    assert state.current_weights == ()


def test_stale_or_future_portfolio_snapshots_fail_closed() -> None:
    with pytest.raises(ValueError, match="non-valid"):
        PortfolioState.from_account_snapshot(
            snapshot(valuation_status="STALE_INDICATIVE"),
            decision_timestamp=NOW,
        )
    with pytest.raises(ValueError, match="must match"):
        PortfolioState.from_account_snapshot(
            snapshot(timestamp=TimestampNs(NOW.value - 1)),
            decision_timestamp=NOW,
        )


def test_missing_position_mark_and_currency_mismatch_fail_closed() -> None:
    unvalued = position(market_price=None, valuation_status="UNVALUED")
    with pytest.raises(ValueError, match="position valuation"):
        PortfolioState.from_account_snapshot(
            snapshot((unvalued,)), decision_timestamp=NOW
        )
    wrong_currency = position(quote_currency=Currency("USD"))
    with pytest.raises(ValueError, match="quote currency"):
        PortfolioState.from_account_snapshot(
            snapshot((wrong_currency,)), decision_timestamp=NOW
        )


def test_zero_nav_and_duplicate_positions_are_rejected() -> None:
    with pytest.raises(ValueError, match="NAV must be positive"):
        PortfolioState.from_account_snapshot(
            snapshot(nav=Money(Decimal(0), USDT)), decision_timestamp=NOW
        )
    with pytest.raises(ValueError, match="duplicate"):
        PortfolioState.from_account_snapshot(
            snapshot((position(), position())), decision_timestamp=NOW
        )


def test_snapshot_adapter_does_not_mutate_source_snapshot() -> None:
    source = snapshot()
    original = source.positions
    PortfolioState.from_account_snapshot(source, decision_timestamp=NOW)
    assert source.positions is original
    assert source.ledger_sequence == 5
