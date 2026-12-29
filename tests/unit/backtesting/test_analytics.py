from dataclasses import replace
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
            1,
            Decimal(1),
            Decimal(1),
            Decimal(0),
            Decimal(0),
            Decimal(0),
            Decimal(0),
            None,
            None,
            Decimal(0),
            1,
            ("z", "a"),
        )


def equity_point(
    timestamp: int = DAY,
    nav: str = "100",
    period_return: Decimal | None = None,
    *,
    drawdown: str = "0",
    exposure: Decimal | None = Decimal(0),
) -> EquityCurvePoint:
    amount = Decimal(nav)
    return EquityCurvePoint(
        timestamp,
        amount,
        amount,
        Decimal(0),
        Decimal(0),
        Decimal(0),
        Decimal(0),
        exposure,
        period_return,
        Decimal(drawdown),
        1,
        (),
    )


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"nav": Decimal("NaN")}, "must be finite"),
        ({"nav": Decimal("-1")}, "invalid NAV"),
        ({"period_return": Decimal("NaN")}, "period return must be finite"),
        ({"gross_exposure": Decimal("NaN")}, "gross exposure must be finite"),
        ({"ledger_sequence": 0}, "invalid NAV"),
    ],
)
def test_equity_curve_point_rejects_invalid_numeric_fields(changes, message) -> None:
    with pytest.raises(ValueError, match=message):
        replace(equity_point(), **changes)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"trade_id": "bad"}, "trade identity"),
        ({"quantity_bought": Decimal(0)}, "quantities or entry timestamp"),
        ({"quantity_bought": Decimal("NaN")}, "must be finite"),
        ({"exit_timestamp_ns": None}, "closed trade must be fully exited"),
        ({"status": TradeStatus.OPEN, "exit_timestamp_ns": 2 * DAY}, "open trade must retain"),
        ({"source_transaction_ids": ("z", "a")}, "unique and sorted"),
    ],
)
def test_trade_record_rejects_invalid_state(changes, message) -> None:
    with pytest.raises(ValueError, match=message):
        replace(trade("a", "1"), **changes)


def test_performance_metrics_reject_invalid_counts_and_nonfinite_totals() -> None:
    curve = build_equity_curve((snapshot(0, "100", 1), snapshot(DAY, "101", 2)))
    metrics = calculate_performance_metrics(curve, (), (), CONFIG)
    with pytest.raises(ValueError, match="counts must be nonnegative"):
        replace(metrics, closed_trade_count=-1)
    with pytest.raises(ValueError, match="total_return must be finite"):
        replace(metrics, total_return=Decimal("NaN"))


def test_equity_curve_rejects_indicative_valuation() -> None:
    first = snapshot(0, "100", 1)
    second = snapshot(DAY, "101", 2)
    object.__setattr__(second, "valuation_status", "INDICATIVE")
    with pytest.raises(ValueError, match="strict, non-indicative"):
        build_equity_curve((first, second))


def test_trade_aggregation_rejects_empty_duplicate_and_unidentified_records() -> None:
    with pytest.raises(ValueError, match="requires ledger transactions"):
        aggregate_trades(())
    initial = transaction(1, TransactionType.INITIAL_CAPITAL, 0, instrument=None)
    duplicate = replace(
        transaction(2, TransactionType.PURCHASE, 1, quantity_delta="1"),
        transaction_id=initial.transaction_id,
    )
    with pytest.raises(ValueError, match="transaction IDs must be unique"):
        aggregate_trades((initial, duplicate))
    missing_instrument = transaction(
        2, TransactionType.PURCHASE, 1, instrument=None, quantity_delta="1"
    )
    with pytest.raises(ValueError, match="missing instrument identity"):
        aggregate_trades((initial, missing_instrument))


def test_trade_aggregation_combines_multiple_entries_in_one_open_episode() -> None:
    trades = aggregate_trades(
        (
            transaction(1, TransactionType.INITIAL_CAPITAL, 0, instrument=None),
            transaction(2, TransactionType.PURCHASE, 10, quantity_delta="1"),
            transaction(3, TransactionType.PURCHASE, 20, quantity_delta="2"),
            transaction(4, TransactionType.SALE, 30, quantity_delta="-1", realized="3"),
        )
    )
    assert len(trades) == 1
    assert trades[0].status is TradeStatus.OPEN
    assert trades[0].quantity_bought == Decimal("3")
    assert trades[0].quantity_sold == Decimal("1")
    assert trades[0].realized_pnl == Decimal("3")


def test_metrics_reject_inconsistent_equity_curve_inputs() -> None:
    base = build_equity_curve((snapshot(0, "100", 1), snapshot(DAY, "110", 2)))
    with pytest.raises(ValueError, match="initial equity point"):
        calculate_performance_metrics(
            (replace(base[0], period_return=Decimal(0)), base[1]), (), (), CONFIG
        )
    with pytest.raises(ValueError, match="initial NAV"):
        calculate_performance_metrics((replace(base[0], nav=Decimal(0)), base[1]), (), (), CONFIG)
    with pytest.raises(ValueError, match="post-initial equity points"):
        calculate_performance_metrics(
            (base[0], replace(base[1], period_return=None)), (), (), CONFIG
        )
    with pytest.raises(ValueError, match="strictly increasing"):
        calculate_performance_metrics((base[0], replace(base[1], timestamp_ns=0)), (), (), CONFIG)
    with pytest.raises(ValueError, match="does not reconcile"):
        calculate_performance_metrics(
            (base[0], replace(base[1], period_return=Decimal("0.5"))), (), (), CONFIG
        )


def test_metrics_handle_bankruptcy_constant_returns_and_no_downside() -> None:
    bankrupt_curve = build_equity_curve((snapshot(0, "100", 1), snapshot(DAY, "0", 2)))
    bankrupt = calculate_performance_metrics(bankrupt_curve, (), (), CONFIG)
    assert bankrupt.annualized_return == Decimal(-1)

    flat_curve = build_equity_curve(
        (snapshot(0, "100", 1), snapshot(DAY, "100", 2), snapshot(2 * DAY, "100", 3))
    )
    flat = calculate_performance_metrics(flat_curve, (), (), CONFIG)
    assert flat.annualized_volatility == 0
    assert flat.sharpe_ratio is None
    assert flat.sortino_ratio is None
    assert flat.calmar_ratio is None

    positive_curve = build_equity_curve(
        (snapshot(0, "100", 1), snapshot(DAY, "101", 2), snapshot(2 * DAY, "103", 3))
    )
    positive = calculate_performance_metrics(positive_curve, (), (), CONFIG)
    assert positive.sortino_ratio is None


def test_metrics_include_fill_notional_and_optional_exposure() -> None:
    from types import SimpleNamespace

    snapshots = (snapshot(0, "100", 1), snapshot(DAY, "110", 2))
    object.__setattr__(snapshots[0], "gross_exposure", None)
    object.__setattr__(snapshots[1], "gross_exposure", None)
    curve = build_equity_curve(snapshots)
    fill = SimpleNamespace(
        fill=SimpleNamespace(
            fill_quantity=SimpleNamespace(amount=Decimal("2")),
            fill_price=SimpleNamespace(amount=Decimal("10")),
        )
    )
    metrics = calculate_performance_metrics(curve, (), (fill,), CONFIG)
    assert metrics.gross_traded_notional == Decimal("20")
    assert metrics.turnover_ratio > 0
    assert metrics.average_gross_exposure is None


def test_trade_aggregation_rejects_sale_without_instrument_or_open_episode() -> None:
    initial = transaction(1, TransactionType.INITIAL_CAPITAL, 0, instrument=None)
    missing = transaction(2, TransactionType.SALE, 1, instrument=None, quantity_delta="-1")
    with pytest.raises(ValueError, match="missing instrument identity"):
        aggregate_trades((initial, missing))
