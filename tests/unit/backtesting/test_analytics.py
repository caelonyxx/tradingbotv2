from decimal import Decimal

import pytest

from momentum_research_lab.backtesting.analytics import (
    EquityCurvePoint,
    PerformanceMetricConfig,
    TradeRecord,
    TradeStatus,
    aggregate_trades,
    build_equity_curve,
    calculate_performance_metrics,
)
from momentum_research_lab.domain.primitives import Currency, Money, TimestampNs
from momentum_research_lab.portfolio.cash import CashState
from momentum_research_lab.portfolio.snapshots import AccountSnapshot
from momentum_research_lab.portfolio.transactions import LedgerTransaction, TransactionType

USDT = Currency("USDT")
DAY = 86_400_000_000_000
CONFIG = PerformanceMetricConfig(365, Decimal(0), Decimal(0))


def snapshot(timestamp: int, nav: str, sequence: int, *, account: str = "acct") -> AccountSnapshot:
    amount = Decimal(nav)
    return AccountSnapshot(
        account,
        TimestampNs(timestamp),
        CashState(USDT, amount),
        (),
        Money(amount, USDT),
        Decimal(0),
        Decimal(0),
        Decimal(0),
        Decimal(0),
        Decimal(0),
        Decimal(0),
        Decimal(1),
        "VALID",
        sequence,
        "a" * 64,
        (),
    )


def transaction(
    sequence: int,
    kind: TransactionType,
    timestamp: int,
    *,
    instrument: str | None = "BTCUSDT",
    quantity_delta: str = "0",
    realized: str = "0",
    correction_of: str | None = None,
    correction_reason: str | None = None,
) -> LedgerTransaction:
    return LedgerTransaction(
        f"{sequence:064x}",
        kind,
        "acct",
        None,
        None,
        None,
        instrument if kind in {TransactionType.PURCHASE, TransactionType.SALE} else None,
        TimestampNs(timestamp),
        Decimal(quantity_delta),
        Decimal(0),
        Decimal(0),
        Decimal(0),
        Decimal(realized),
        "fixture",
        f"key-{sequence}",
        sequence,
        "a" * 64,
        "b" * 64,
        "c" * 64,
        "d" * 64,
        correction_of,
        correction_reason,
    )


def trade(trade_id: str, pnl: str, status: TradeStatus = TradeStatus.CLOSED) -> TradeRecord:
    return TradeRecord(
        trade_id * 64,
        "BTCUSDT",
        status,
        DAY,
        2 * DAY if status is TradeStatus.CLOSED else None,
        Decimal("1"),
        Decimal("1") if status is TradeStatus.CLOSED else Decimal(0),
        Decimal(pnl),
        (("1" if trade_id == "a" else "2") * 64,),
    )


def test_equity_curve_returns_high_water_and_drawdown() -> None:
    curve = build_equity_curve(
        (snapshot(0, "100", 1), snapshot(DAY, "120", 2), snapshot(2 * DAY, "90", 3))
    )
    assert tuple(item.period_return for item in curve) == (
        None,
        Decimal("0.2"),
        Decimal("-0.25"),
    )
    assert tuple(item.drawdown for item in curve) == (
        Decimal(0),
        Decimal(0),
        Decimal("-0.25"),
    )
    assert curve[-1].cash == Decimal("90")
    assert curve[-1].ledger_sequence == 3


def test_equity_curve_rejects_short_or_invalid_series() -> None:
    with pytest.raises(ValueError, match="initial snapshot"):
        build_equity_curve((snapshot(0, "100", 1),))
    with pytest.raises(ValueError, match="strictly time ordered"):
        build_equity_curve((snapshot(0, "100", 1), snapshot(0, "101", 2)))
    with pytest.raises(ValueError, match="mix accounts"):
        build_equity_curve((snapshot(0, "100", 1), snapshot(DAY, "101", 2, account="other")))
    with pytest.raises(ValueError, match="initial NAV"):
        build_equity_curve((snapshot(0, "0", 1), snapshot(DAY, "1", 2)))


def test_equity_curve_rejects_return_after_zero_nav() -> None:
    with pytest.raises(ValueError, match="after NAV reaches zero"):
        build_equity_curve(
            (snapshot(0, "100", 1), snapshot(DAY, "0", 2), snapshot(2 * DAY, "10", 3))
        )


def test_equity_curve_rejects_nonfinite_nav() -> None:
    invalid = snapshot(0, "100", 1)
    object.__setattr__(invalid.nav, "amount", Decimal("NaN"))
    with pytest.raises(ValueError, match="finite and nonnegative"):
        build_equity_curve((invalid, snapshot(DAY, "100", 2)))


def test_trade_aggregation_handles_partial_close_full_close_and_reopen() -> None:
    ledger = (
        transaction(1, TransactionType.INITIAL_CAPITAL, 0, instrument=None),
        transaction(2, TransactionType.PURCHASE, 10, quantity_delta="2"),
        transaction(3, TransactionType.SALE, 20, quantity_delta="-1", realized="5"),
        transaction(4, TransactionType.SALE, 30, quantity_delta="-1", realized="-1"),
        transaction(5, TransactionType.PURCHASE, 40, quantity_delta="1"),
    )
    trades = aggregate_trades(ledger)
    assert len(trades) == 2
    closed, opened = trades
    assert closed.status is TradeStatus.CLOSED
    assert closed.quantity_bought == Decimal("2")
    assert closed.quantity_sold == Decimal("2")
    assert closed.realized_pnl == Decimal("4")
    assert closed.exit_timestamp_ns == 30
    assert opened.status is TradeStatus.OPEN
    assert opened.quantity_bought == Decimal("1")
    assert opened.quantity_sold == 0


def test_trade_aggregation_rejects_unmatched_sale_and_correction() -> None:
    with pytest.raises(ValueError, match="no matching open position"):
        aggregate_trades((transaction(1, TransactionType.SALE, 1, quantity_delta="-1"),))
    with pytest.raises(ValueError, match="correction must identify"):
        aggregate_trades((transaction(1, TransactionType.CORRECTION, 1),))


def test_trade_aggregation_rejects_noncanonical_ledger_order() -> None:
    with pytest.raises(ValueError, match="ordered by sequence"):
        aggregate_trades(
            (
                transaction(2, TransactionType.PURCHASE, 1, quantity_delta="1"),
                transaction(1, TransactionType.INITIAL_CAPITAL, 0, instrument=None),
            )
        )
    with pytest.raises(ValueError, match="unique"):
        aggregate_trades(
            (
                transaction(1, TransactionType.INITIAL_CAPITAL, 0, instrument=None),
                transaction(1, TransactionType.PURCHASE, 1, quantity_delta="1"),
            )
        )


def test_trade_aggregation_rejects_invalid_purchase_and_sale_quantities() -> None:
    with pytest.raises(ValueError, match="purchase transaction quantity"):
        aggregate_trades((transaction(1, TransactionType.PURCHASE, 1, quantity_delta="0"),))
    with pytest.raises(ValueError, match="no matching open position"):
        aggregate_trades(
            (
                transaction(1, TransactionType.PURCHASE, 1, quantity_delta="1"),
                transaction(2, TransactionType.SALE, 2, quantity_delta="-2"),
            )
        )


def test_performance_metrics_cover_returns_drawdown_trades_and_turnover() -> None:
    curve = build_equity_curve(
        (
            snapshot(0, "100", 1),
            snapshot(DAY, "110", 2),
            snapshot(2 * DAY, "99", 3),
            snapshot(3 * DAY, "110", 4),
        )
    )
    metrics = calculate_performance_metrics(
        curve,
        (trade("a", "20"), trade("b", "-10"), trade("c", "0", TradeStatus.OPEN)),
        (),
        CONFIG,
    )
    assert metrics.total_return == Decimal("0.1")
    assert metrics.maximum_drawdown == Decimal("-0.1")
    assert metrics.closed_trade_count == 2
    assert metrics.open_trade_count == 1
    assert metrics.winning_trade_count == 1
    assert metrics.losing_trade_count == 1
    assert metrics.win_rate == Decimal("0.5")
    assert metrics.gross_profit == Decimal("20")
    assert metrics.gross_loss == Decimal("10")
    assert metrics.profit_factor == Decimal("2")
    assert metrics.average_win == Decimal("20")
    assert metrics.average_loss == Decimal("-10")
    assert metrics.annualized_volatility is not None
    assert metrics.sharpe_ratio is not None
    assert metrics.sortino_ratio is not None
    assert metrics.calmar_ratio is not None
    assert metrics.total_fees == 0
    assert metrics.observation_count == 3


def test_metrics_handle_single_period_no_losses_and_no_drawdown() -> None:
    curve = build_equity_curve((snapshot(0, "100", 1), snapshot(DAY, "110", 2)))
    metrics = calculate_performance_metrics(curve, (trade("a", "5"),), (), CONFIG)
    assert metrics.annualized_volatility is None
    assert metrics.sharpe_ratio is None
    assert metrics.sortino_ratio is None
    assert metrics.maximum_drawdown == 0
    assert metrics.calmar_ratio is None
    assert metrics.profit_factor is None
    assert metrics.win_rate == 1
    assert metrics.gross_profit == 5
    assert metrics.average_loss is None


def test_metrics_return_none_for_missing_trade_statistics() -> None:
    curve = build_equity_curve((snapshot(0, "100", 1), snapshot(DAY, "100", 2)))
    metrics = calculate_performance_metrics(curve, (), (), CONFIG)
    assert metrics.win_rate is None
    assert metrics.profit_factor is None
    assert metrics.average_win is None
    assert metrics.average_loss is None
    assert metrics.average_gross_exposure == 0


def test_metrics_reject_curve_without_return_observation() -> None:
    with pytest.raises(ValueError, match="at least one return"):
        calculate_performance_metrics(
            (build_equity_curve((snapshot(0, "100", 1), snapshot(DAY, "100", 2)))[0],),
            (),
            (),
            CONFIG,
        )


def test_performance_metric_config_validates_annualization_inputs() -> None:
    with pytest.raises(ValueError, match="positive integer"):
        PerformanceMetricConfig(0, Decimal(0))
    with pytest.raises(ValueError, match="greater than -1"):
        PerformanceMetricConfig(365, Decimal(-1))
    with pytest.raises(ValueError, match="greater than -1"):
        PerformanceMetricConfig(365, Decimal(0), Decimal(-1))


def test_equity_curve_point_rejects_unsorted_dataset_references() -> None:
    with pytest.raises(ValueError, match="canonically ordered"):
        EquityCurvePoint(
            1, Decimal(1), Decimal(1), Decimal(0), Decimal(0), Decimal(0),
            Decimal(0), None, None, Decimal(0), 1, ("z", "a"),
        )
