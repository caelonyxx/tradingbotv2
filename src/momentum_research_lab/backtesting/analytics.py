"""Deterministic equity-curve, trade and portfolio-performance analytics."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, localcontext
from enum import StrEnum
from hashlib import sha256

from momentum_research_lab.execution.oms.models import SimulatedFillRecord
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.portfolio.snapshots import AccountSnapshot
from momentum_research_lab.portfolio.transactions import LedgerTransaction, TransactionType

_DAY_NS = 86_400_000_000_000


class TradeStatus(StrEnum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"


@dataclass(frozen=True, slots=True)
class EquityCurvePoint:
    timestamp_ns: int
    nav: Decimal
    cash: Decimal
    inventory_value: Decimal
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    total_fees: Decimal
    gross_exposure: Decimal | None
    period_return: Decimal | None
    drawdown: Decimal
    ledger_sequence: int
    dataset_revision_references: tuple[str, ...]

    def __post_init__(self) -> None:
        for name in (
            "nav",
            "cash",
            "inventory_value",
            "realized_pnl",
            "unrealized_pnl",
            "total_fees",
            "drawdown",
        ):
            value = getattr(self, name)
            if not value.is_finite():
                raise ValueError(f"{name} must be finite")
        if self.nav < 0 or self.total_fees < 0 or self.ledger_sequence < 1:
            raise ValueError("equity point contains invalid NAV, fees or ledger sequence")
        if self.period_return is not None and not self.period_return.is_finite():
            raise ValueError("period return must be finite")
        if self.gross_exposure is not None and not self.gross_exposure.is_finite():
            raise ValueError("gross exposure must be finite when available")
        if self.dataset_revision_references != tuple(sorted(set(self.dataset_revision_references))):
            raise ValueError("dataset references must be unique and canonically ordered")


@dataclass(frozen=True, slots=True)
class TradeRecord:
    trade_id: str
    instrument_id: str
    status: TradeStatus
    entry_timestamp_ns: int
    exit_timestamp_ns: int | None
    quantity_bought: Decimal
    quantity_sold: Decimal
    realized_pnl: Decimal
    source_transaction_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if len(self.trade_id) != 64 or not self.instrument_id.strip():
            raise ValueError("trade identity is invalid")
        if any(
            not value.is_finite()
            for value in (self.quantity_bought, self.quantity_sold, self.realized_pnl)
        ):
            raise ValueError("trade quantities and realized PnL must be finite")
        if self.entry_timestamp_ns < 0 or self.quantity_bought <= 0 or self.quantity_sold < 0:
            raise ValueError("trade quantities or entry timestamp are invalid")
        if self.status is TradeStatus.CLOSED:
            if self.exit_timestamp_ns is None or self.quantity_sold != self.quantity_bought:
                raise ValueError("closed trade must be fully exited")
        elif self.exit_timestamp_ns is not None or self.quantity_sold >= self.quantity_bought:
            raise ValueError("open trade must retain positive remaining quantity")
        if self.source_transaction_ids != tuple(sorted(set(self.source_transaction_ids))):
            raise ValueError("trade transaction references must be unique and sorted")


@dataclass(frozen=True, slots=True)
class PerformanceMetricConfig:
    """Explicit annualization and hurdle assumptions for daily crypto observations."""

    periods_per_year: int
    risk_free_rate_annual: Decimal
    target_return_annual: Decimal = Decimal(0)

    def __post_init__(self) -> None:
        if (
            isinstance(self.periods_per_year, bool)
            or not isinstance(self.periods_per_year, int)
            or self.periods_per_year <= 0
        ):
            raise ValueError("periods_per_year must be a positive integer")
        for name in ("risk_free_rate_annual", "target_return_annual"):
            value = getattr(self, name)
            if not value.is_finite() or value <= Decimal(-1):
                raise ValueError(f"{name} must be finite and greater than -1")


@dataclass(frozen=True, slots=True)
class PerformanceMetrics:
    total_return: Decimal
    annualized_return: Decimal
    annualized_volatility: Decimal | None
    sharpe_ratio: Decimal | None
    sortino_ratio: Decimal | None
    maximum_drawdown: Decimal
    calmar_ratio: Decimal | None
    closed_trade_count: int
    open_trade_count: int
    winning_trade_count: int
    losing_trade_count: int
    win_rate: Decimal | None
    gross_profit: Decimal
    gross_loss: Decimal
    profit_factor: Decimal | None
    average_win: Decimal | None
    average_loss: Decimal | None
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    total_fees: Decimal
    gross_traded_notional: Decimal
    turnover_ratio: Decimal
    average_gross_exposure: Decimal | None
    observation_count: int

    def __post_init__(self) -> None:
        if self.closed_trade_count < 0 or self.open_trade_count < 0 or self.observation_count < 1:
            raise ValueError("performance counts must be nonnegative and observations nonempty")
        for name in (
            "total_return",
            "annualized_return",
            "maximum_drawdown",
            "gross_profit",
            "gross_loss",
            "realized_pnl",
            "unrealized_pnl",
            "total_fees",
            "gross_traded_notional",
            "turnover_ratio",
        ):
            if not getattr(self, name).is_finite():
                raise ValueError(f"{name} must be finite")


@dataclass(slots=True)
class _OpenTrade:
    instrument_id: str
    entry_timestamp_ns: int
    quantity_bought: Decimal
    quantity_remaining: Decimal
    quantity_sold: Decimal
    realized_pnl: Decimal
    transaction_ids: list[str]


def build_equity_curve(snapshots: Sequence[AccountSnapshot]) -> tuple[EquityCurvePoint, ...]:
    """Project strict account snapshots into a causally ordered NAV curve."""
    if len(snapshots) < 2:
        raise ValueError("equity curve requires an initial snapshot and at least one observation")
    ordered = tuple(snapshots)
    account_id = ordered[0].account_id
    currency = ordered[0].cash.currency
    previous_timestamp = -1
    previous_nav: Decimal | None = None
    high_water_mark = Decimal(0)
    points: list[EquityCurvePoint] = []
    with localcontext() as ctx:
        ctx.prec = 34
        for snapshot in ordered:
            timestamp = snapshot.timestamp_ns.value
            nav = snapshot.nav.amount
            if snapshot.account_id != account_id or snapshot.cash.currency != currency:
                raise ValueError("equity curve cannot mix accounts or currencies")
            if snapshot.valuation_status != "VALID":
                raise ValueError("equity curve requires strict, non-indicative valuation snapshots")
            if timestamp <= previous_timestamp:
                raise ValueError("equity snapshots must be strictly time ordered")
            if not nav.is_finite() or nav < 0:
                raise ValueError("equity curve NAV must be finite and nonnegative")
            period_return: Decimal | None = None
            if previous_nav is None:
                if nav <= 0:
                    raise ValueError("initial NAV must be positive")
                high_water_mark = nav
            else:
                if previous_nav <= 0:
                    raise ValueError("period return is undefined after NAV reaches zero")
                period_return = nav / previous_nav - Decimal(1)
                high_water_mark = max(high_water_mark, nav)
            drawdown = nav / high_water_mark - Decimal(1)
            points.append(
                EquityCurvePoint(
                    timestamp,
                    nav,
                    snapshot.cash.total,
                    snapshot.inventory_value,
                    snapshot.realized_pnl,
                    snapshot.unrealized_pnl,
                    snapshot.total_fees,
                    snapshot.gross_exposure,
                    period_return,
                    drawdown,
                    snapshot.ledger_sequence,
                    snapshot.dataset_revision_references,
                )
            )
            previous_timestamp = timestamp
            previous_nav = nav
    return tuple(points)


def aggregate_trades(
    transactions: Sequence[LedgerTransaction],
) -> tuple[TradeRecord, ...]:
    """Aggregate weighted-average-cost ledger fills into flat-to-flat long trade episodes."""
    ordered = tuple(transactions)
    if not ordered:
        raise ValueError("trade aggregation requires ledger transactions")
    if tuple(item.ledger_sequence for item in ordered) != tuple(
        sorted(item.ledger_sequence for item in ordered)
    ):
        raise ValueError("ledger transactions must be ordered by sequence")
    if len({item.ledger_sequence for item in ordered}) != len(ordered):
        raise ValueError("ledger transaction sequences must be unique")
    transaction_ids = tuple(item.transaction_id for item in ordered)
    if len(set(transaction_ids)) != len(transaction_ids):
        raise ValueError("ledger transaction IDs must be unique")
    active: dict[str, _OpenTrade] = {}
    completed: list[TradeRecord] = []
    for transaction in ordered:
        if transaction.transaction_type is TransactionType.CORRECTION:
            raise ValueError("trade aggregation requires corrections to be independently resolved")
        if transaction.transaction_type not in {TransactionType.PURCHASE, TransactionType.SALE}:
            continue
        instrument = transaction.instrument_id
        if instrument is None:
            raise ValueError("trade transaction is missing instrument identity")
        state = active.get(instrument)
        if transaction.transaction_type is TransactionType.PURCHASE:
            quantity = transaction.quantity_delta
            if quantity <= 0:
                raise ValueError("purchase transaction quantity must be positive")
            if state is None:
                state = _OpenTrade(
                    instrument,
                    transaction.timestamp_ns.value,
                    Decimal(0),
                    Decimal(0),
                    Decimal(0),
                    Decimal(0),
                    [],
                )
                active[instrument] = state
            state.quantity_bought += quantity
            state.quantity_remaining += quantity
            state.transaction_ids.append(transaction.transaction_id)
            continue
        quantity = -transaction.quantity_delta
        if quantity <= 0 or state is None or quantity > state.quantity_remaining:
            raise ValueError("sale transaction has no matching open position quantity")
        state.quantity_remaining -= quantity
        state.quantity_sold += quantity
        state.realized_pnl += transaction.realized_pnl_delta
        state.transaction_ids.append(transaction.transaction_id)
        if state.quantity_remaining == 0:
            payload = {
                "instrument_id": instrument,
                "entry_timestamp_ns": state.entry_timestamp_ns,
                "exit_timestamp_ns": transaction.timestamp_ns.value,
                "source_transaction_ids": tuple(sorted(state.transaction_ids)),
            }
            completed.append(
                TradeRecord(
                    sha256(canonical_json_bytes(payload)).hexdigest(),
                    instrument,
                    TradeStatus.CLOSED,
                    state.entry_timestamp_ns,
                    transaction.timestamp_ns.value,
                    state.quantity_bought,
                    state.quantity_sold,
                    state.realized_pnl,
                    tuple(sorted(state.transaction_ids)),
                )
            )
            del active[instrument]
    for instrument, state in sorted(active.items()):
        payload = {
            "instrument_id": instrument,
            "entry_timestamp_ns": state.entry_timestamp_ns,
            "exit_timestamp_ns": None,
            "source_transaction_ids": tuple(sorted(state.transaction_ids)),
        }
        completed.append(
            TradeRecord(
                sha256(canonical_json_bytes(payload)).hexdigest(),
                instrument,
                TradeStatus.OPEN,
                state.entry_timestamp_ns,
                None,
                state.quantity_bought,
                state.quantity_sold,
                state.realized_pnl,
                tuple(sorted(state.transaction_ids)),
            )
        )
    return tuple(
        sorted(
            completed,
            key=lambda item: (
                item.entry_timestamp_ns,
                item.instrument_id,
                item.trade_id,
            ),
        )
    )


def calculate_performance_metrics(
    equity_curve: Sequence[EquityCurvePoint],
    trades: Sequence[TradeRecord],
    fills: Sequence[SimulatedFillRecord],
    config: PerformanceMetricConfig,
) -> PerformanceMetrics:
    """Calculate explicitly defined portfolio and closed-trade statistics."""
    curve = tuple(equity_curve)
    if len(curve) < 2:
        raise ValueError("performance metrics require at least one return observation")
    if curve[0].period_return is not None:
        raise ValueError("initial equity point cannot contain a period return")
    if curve[0].nav <= 0:
        raise ValueError("initial NAV must be positive")
    if any(point.period_return is None for point in curve[1:]):
        raise ValueError("all post-initial equity points require a period return")
    with localcontext() as validation_context:
        validation_context.prec = 34
        for previous, current in zip(curve, curve[1:], strict=False):
            if current.timestamp_ns <= previous.timestamp_ns:
                raise ValueError("performance curve timestamps must be strictly increasing")
            expected_return = current.nav / previous.nav - Decimal(1)
            if current.period_return != expected_return:
                raise ValueError("equity period return does not reconcile to adjacent NAV values")
    returns = tuple(point.period_return for point in curve[1:] if point.period_return is not None)
    initial_nav, final_nav = curve[0].nav, curve[-1].nav
    with localcontext() as ctx:
        ctx.prec = 34
        total_return = final_nav / initial_nav - Decimal(1)
        elapsed_ns = curve[-1].timestamp_ns - curve[0].timestamp_ns
        if elapsed_ns <= 0:
            raise ValueError("equity curve elapsed time must be positive")
        if final_nav == 0:
            annualized_return = Decimal(-1)
        else:
            exponent = Decimal(config.periods_per_year * _DAY_NS) / Decimal(elapsed_ns)
            annualized_return = (final_nav / initial_nav) ** exponent - Decimal(1)

        mean_return = sum(returns, Decimal(0)) / Decimal(len(returns))
        annualized_volatility: Decimal | None = None
        sharpe: Decimal | None = None
        sortino: Decimal | None = None
        if len(returns) >= 2:
            variance = sum(((value - mean_return) ** 2 for value in returns), Decimal(0))
            daily_std = (variance / Decimal(len(returns) - 1)).sqrt()
            annualized_volatility = daily_std * Decimal(config.periods_per_year).sqrt()
            if daily_std > 0:
                daily_risk_free = (Decimal(1) + config.risk_free_rate_annual) ** (
                    Decimal(1) / Decimal(config.periods_per_year)
                ) - Decimal(1)
                excess = tuple(value - daily_risk_free for value in returns)
                sharpe = (
                    sum(excess, Decimal(0))
                    / Decimal(len(excess))
                    / daily_std
                    * Decimal(config.periods_per_year).sqrt()
                )
            daily_target = (Decimal(1) + config.target_return_annual) ** (
                Decimal(1) / Decimal(config.periods_per_year)
            ) - Decimal(1)
            downside = tuple(min(value - daily_target, Decimal(0)) for value in returns)
            downside_deviation = (
                sum((value * value for value in downside), Decimal(0)) / Decimal(len(downside))
            ).sqrt()
            if downside_deviation > 0:
                target_adjusted_mean = sum(
                    (value - daily_target for value in returns), Decimal(0)
                ) / Decimal(len(returns))
                sortino = (
                    target_adjusted_mean
                    / downside_deviation
                    * Decimal(config.periods_per_year).sqrt()
                )

        maximum_drawdown = min((point.drawdown for point in curve), default=Decimal(0))
        calmar = annualized_return / abs(maximum_drawdown) if maximum_drawdown < 0 else None
        closed = tuple(item for item in trades if item.status is TradeStatus.CLOSED)
        open_count = sum(item.status is TradeStatus.OPEN for item in trades)
        wins = tuple(item.realized_pnl for item in closed if item.realized_pnl > 0)
        losses = tuple(item.realized_pnl for item in closed if item.realized_pnl < 0)
        gross_profit = sum(wins, Decimal(0))
        gross_loss = -sum(losses, Decimal(0))
        win_rate = Decimal(len(wins)) / Decimal(len(closed)) if closed else None
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else None
        average_win = gross_profit / Decimal(len(wins)) if wins else None
        average_loss = -gross_loss / Decimal(len(losses)) if losses else None
        gross_notional = sum(
            (abs(item.fill.fill_quantity.amount * item.fill.fill_price.amount) for item in fills),
            Decimal(0),
        )
        average_nav = sum((point.nav for point in curve), Decimal(0)) / Decimal(len(curve))
        turnover = gross_notional / average_nav if average_nav > 0 else Decimal(0)
        exposures = tuple(
            point.gross_exposure for point in curve if point.gross_exposure is not None
        )
        average_exposure = (
            sum(exposures, Decimal(0)) / Decimal(len(exposures)) if exposures else None
        )
        last = curve[-1]
        return PerformanceMetrics(
            total_return,
            annualized_return,
            annualized_volatility,
            sharpe,
            sortino,
            maximum_drawdown,
            calmar,
            len(closed),
            open_count,
            len(wins),
            len(losses),
            win_rate,
            gross_profit,
            gross_loss,
            profit_factor,
            average_win,
            average_loss,
            last.realized_pnl,
            last.unrealized_pnl,
            last.total_fees,
            gross_notional,
            turnover,
            average_exposure,
            len(returns),
        )
