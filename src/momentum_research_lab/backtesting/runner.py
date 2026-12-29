"""Deterministic daily replay from Stage 5 proposals through Stage 6 execution."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256

from momentum_research_lab.backtesting.analytics import (
    EquityCurvePoint,
    PerformanceMetricConfig,
    PerformanceMetrics,
    TradeRecord,
    aggregate_trades,
    build_equity_curve,
    calculate_performance_metrics,
)
from momentum_research_lab.domain.enums import EventType, ExecutionModel
from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.domain.experiments import ExperimentManifest
from momentum_research_lab.domain.identifiers import InstrumentId, RunId
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine.events.handlers import HandlerRegistration
from momentum_research_lab.engine.events.payloads import MarketDataReferencePayload
from momentum_research_lab.engine.events.results import HandlerResult
from momentum_research_lab.execution.config import ExecutionConfig
from momentum_research_lab.execution.execution_batches import build_execution_batch
from momentum_research_lab.execution.oms.batch import BatchExecutionResult
from momentum_research_lab.execution.oms.models import OrderRecord, SimulatedFillRecord
from momentum_research_lab.execution.oms.order_manager import OrderManager
from momentum_research_lab.execution.planner import InstrumentMetadataLookup, RebalancePlanner
from momentum_research_lab.execution.prices import DecisionPrice, ExecutionPrice
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.portfolio.account import PortfolioAccount
from momentum_research_lab.portfolio.ledger import PortfolioLedger
from momentum_research_lab.portfolio.snapshots import AccountSnapshot, build_snapshot
from momentum_research_lab.portfolio.transactions import LedgerTransaction, TransactionType
from momentum_research_lab.portfolio.valuation import ValuationMark
from momentum_research_lab.strategies.multi_instrument import TargetPortfolioProposal

_DAY_NS = 86_400_000_000_000


@dataclass(frozen=True, slots=True)
class BacktestDay:
    """One daily decision and its strictly separated next-open execution inputs."""

    proposal: TargetPortfolioProposal
    decision_events: tuple[EventEnvelope, ...]
    decision_prices: tuple[tuple[InstrumentId, DecisionPrice], ...]
    execution_prices: tuple[tuple[InstrumentId, ExecutionPrice], ...]
    decision_marks: tuple[tuple[InstrumentId, ValuationMark], ...]
    close_marks: tuple[tuple[InstrumentId, ValuationMark], ...]
    identities: tuple[tuple[InstrumentId, InstrumentIdentity], ...]
    metadata_lookup: InstrumentMetadataLookup
    run_id: RunId
    execution_config: ExecutionConfig
    close_timestamp_ns: TimestampNs

    def __post_init__(self) -> None:
        if not self.decision_events:
            raise ValueError("backtest day requires source BAR_CLOSE evidence")
        decision_ns = self.proposal.decision_ts_ns.value
        execution_ns = self.proposal.eligible_execution_ts_ns.value
        if execution_ns < decision_ns:
            raise ValueError("backtest execution cannot precede its strategy decision")
        if self.close_timestamp_ns.value <= execution_ns:
            raise ValueError("daily close valuation must follow the execution boundary")
        if self.close_timestamp_ns.value - decision_ns != _DAY_NS:
            raise ValueError("daily backtest observations must span exactly one UTC day")
        event_ids = tuple(str(item.event_id) for item in self.decision_events)
        if len(event_ids) != len(set(event_ids)):
            raise ValueError("decision market-data event IDs must be unique")
        event_instruments: set[str] = set()
        for event in self.decision_events:
            if (
                event.event_type is not EventType.BAR_CLOSE
                or event.barrier_ts_ns != self.proposal.decision_ts_ns
            ):
                raise ValueError(
                    "decision evidence must be BAR_CLOSE at the proposal decision boundary"
                )
            if not isinstance(event.payload, MarketDataReferencePayload):
                raise TypeError("decision BAR_CLOSE event requires market-data reference payload")
            if (
                event.payload.event_kind != EventType.BAR_CLOSE.value
                or event.payload.valid_to_ns is None
                or event.payload.valid_to_ns.value > decision_ns
            ):
                raise ValueError("decision BAR_CLOSE valid-time interval extends beyond decision")
            if (
                event.payload.dataset_id != self.proposal.dataset_id
                or event.payload.dataset_revision_id != self.proposal.dataset_revision_id
            ):
                raise ValueError("decision event dataset provenance differs from the proposal")
            instrument = str(event.payload.instrument_id)
            if instrument in event_instruments:
                raise ValueError("decision events contain duplicate instrument bars")
            event_instruments.add(instrument)
        for name, pairs in (
            ("decision prices", self.decision_prices),
            ("execution prices", self.execution_prices),
            ("decision marks", self.decision_marks),
            ("close marks", self.close_marks),
            ("instrument identities", self.identities),
        ):
            keys = tuple(str(item[0]) for item in pairs)
            if keys != tuple(sorted(set(keys))):
                raise ValueError(f"{name} must have unique, canonically ordered instrument IDs")
        for _instrument, decision_price in self.decision_prices:
            if decision_price.timestamp_ns != self.proposal.decision_ts_ns:
                raise ValueError("decision price is not at the strategy decision boundary")
            if decision_price.dataset_revision_id != self.proposal.dataset_revision_id:
                raise ValueError("decision price dataset revision differs from the proposal")
        for _instrument, execution_price in self.execution_prices:
            if execution_price.timestamp_ns.value != execution_ns:
                raise ValueError("execution price is not at the eligible next-open boundary")
            if execution_price.dataset_revision_id != self.proposal.dataset_revision_id:
                raise ValueError("execution price dataset revision differs from the proposal")
        for _instrument, mark in self.decision_marks:
            if mark.timestamp_ns != self.proposal.decision_ts_ns:
                raise ValueError("decision valuation mark is not point-in-time")
        for _instrument, mark in self.close_marks:
            if mark.timestamp_ns != self.close_timestamp_ns:
                raise ValueError("close valuation mark is not at the daily close")
        for instrument, identity in self.identities:
            if identity.instrument_id != instrument:
                raise ValueError("instrument identity key differs from its canonical identity")
        decision_reference_ids = {str(item[0]) for item in self.proposal.decision_refs}
        if not decision_reference_ids.issubset(event_instruments):
            raise ValueError("proposal decision references lack matching BAR_CLOSE source evidence")


@dataclass(frozen=True, slots=True)
class BacktestDayResult:
    proposal_id: str
    plan_id: str
    batch_id: str
    decision_snapshot: AccountSnapshot
    execution_result: BatchExecutionResult
    close_snapshot: AccountSnapshot


@dataclass(frozen=True, slots=True)
class BacktestRunResult:
    manifest: ExperimentManifest
    day_results: tuple[BacktestDayResult, ...]
    account_snapshots: tuple[AccountSnapshot, ...]
    equity_curve: tuple[EquityCurvePoint, ...]
    trades: tuple[TradeRecord, ...]
    metrics: PerformanceMetrics
    orders: tuple[OrderRecord, ...]
    fills: tuple[SimulatedFillRecord, ...]
    ledger_transactions: tuple[LedgerTransaction, ...]
    result_digest: str

    def __post_init__(self) -> None:
        if len(self.result_digest) != 64 or any(
            character not in "0123456789abcdef" for character in self.result_digest
        ):
            raise ValueError("backtest result digest must be lowercase SHA-256")
        if not self.day_results or len(self.account_snapshots) != len(self.day_results) + 1:
            raise ValueError("backtest result must contain daily outcomes and one initial snapshot")
        if len(self.equity_curve) != len(self.account_snapshots):
            raise ValueError("equity curve must reconcile one-to-one with account snapshots")


class BacktestRunner:
    """Compose Stage 5 proposals with accepted Stage 6 planning, OMS and ledger contracts."""

    def __init__(
        self,
        account: PortfolioAccount,
        ledger: PortfolioLedger,
        order_manager: OrderManager,
        planner: RebalancePlanner | None = None,
    ) -> None:
        if order_manager.ledger is not ledger:
            raise ValueError("backtest OMS and runner must share the same portfolio ledger")
        self.account = account
        self.ledger = ledger
        self.order_manager = order_manager
        self.planner = planner or RebalancePlanner()
        self._started = False
        self._bar_handler_id = f"stage-6.5-backtest-bar-close:{account.account_id}"
        if self._bar_handler_id in self.order_manager.scheduler.event_bus._handlers:
            raise ValueError("backtest BAR_CLOSE handler is already registered")
        self.order_manager.scheduler.event_bus.register_handler(
            HandlerRegistration(
                self._bar_handler_id,
                frozenset({EventType.BAR_CLOSE}),
                0,
                self._acknowledge_bar_close,
            )
        )

    def _acknowledge_bar_close(self, event: EventEnvelope) -> HandlerResult:
        if event.event_type is not EventType.BAR_CLOSE:
            raise TypeError("backtest source handler only accepts BAR_CLOSE events")
        return HandlerResult(self._bar_handler_id)

    def run(
        self,
        manifest: ExperimentManifest,
        days: Sequence[BacktestDay],
        metrics_config: PerformanceMetricConfig,
    ) -> BacktestRunResult:
        """Run a complete daily replay; a partially executed runner cannot be restarted."""
        ordered_days = tuple(days)
        self._validate_initial_state(manifest, ordered_days)
        if self._started:
            raise RuntimeError("backtest runner instances are single-use")
        self._started = True

        snapshots: list[AccountSnapshot] = []
        outcomes: list[BacktestDayResult] = []
        previous_close: AccountSnapshot | None = None
        for index, day in enumerate(ordered_days):
            decision_ts = day.proposal.decision_ts_ns
            for event in day.decision_events:
                self.order_manager.scheduler.schedule(event)
            while self.order_manager.process_next(through=decision_ts) is not None:
                pass
            if self.order_manager.scheduler.clock.current_time_ns != decision_ts:
                raise RuntimeError(
                    "Stage 4 decision barrier did not complete at the proposal timestamp"
                )

            decision_snapshot = build_snapshot(
                self.account,
                self.ledger.state,
                decision_ts,
                dict(day.decision_marks),
                dataset_revision_references=(
                    f"{day.proposal.dataset_id}:{day.proposal.dataset_revision_id}",
                ),
            )
            if index == 0:
                snapshots.append(decision_snapshot)
            elif previous_close != decision_snapshot:
                raise ValueError(
                    "next decision snapshot does not reconcile to the preceding daily close"
                )

            plan = self.planner.plan(
                day.proposal,
                self.account,
                decision_snapshot,
                dict(day.decision_prices),
                day.metadata_lookup,
                dict(day.identities),
                day.run_id,
                day.execution_config,
            )
            batch, _cash_scaling = build_execution_batch(
                plan,
                self.ledger.available_cash,
                dict(day.execution_prices),
                day.execution_config,
            )
            execution_result = self.order_manager.schedule_batch(batch)
            if not execution_result.reconciliation.reconciled:
                raise RuntimeError("OMS-to-ledger reconciliation failed during historical replay")

            close_snapshot = build_snapshot(
                self.account,
                self.ledger.state,
                day.close_timestamp_ns,
                dict(day.close_marks),
                dataset_revision_references=(
                    f"{day.proposal.dataset_id}:{day.proposal.dataset_revision_id}",
                ),
            )
            snapshots.append(close_snapshot)
            previous_close = close_snapshot
            outcomes.append(
                BacktestDayResult(
                    day.proposal.proposal_id,
                    plan.plan_id,
                    batch.batch_id,
                    decision_snapshot,
                    execution_result,
                    close_snapshot,
                )
            )

        curve = build_equity_curve(snapshots)
        transactions = tuple(self.ledger.journal.transactions)
        trades = aggregate_trades(transactions)
        fills = self.order_manager.fills
        orders = self.order_manager.orders
        metrics = calculate_performance_metrics(curve, trades, fills, metrics_config)
        digest_payload = {
            "manifest": manifest,
            "day_results": tuple(
                (item.proposal_id, item.plan_id, item.batch_id, item.execution_result)
                for item in outcomes
            ),
            "equity_curve": curve,
            "trades": trades,
            "metrics": metrics,
            "order_ids": tuple(str(item.intent.order_id) for item in orders),
            "orders": orders,
            "fills": fills,
            "ledger_transactions": transactions,
            "ledger_sequence": self.ledger.state.ledger_sequence,
        }
        digest = sha256(canonical_json_bytes(digest_payload)).hexdigest()
        return BacktestRunResult(
            manifest,
            tuple(outcomes),
            tuple(snapshots),
            curve,
            trades,
            metrics,
            orders,
            fills,
            transactions,
            digest,
        )

    def _validate_initial_state(
        self,
        manifest: ExperimentManifest,
        days: tuple[BacktestDay, ...],
    ) -> None:
        if not days:
            raise ValueError("backtest requires at least one daily observation")
        if self._started:
            raise RuntimeError("backtest runner instances are single-use")
        initial_transactions = tuple(self.ledger.journal.transactions)
        if (
            self.ledger.state.ledger_sequence != 1
            or self.ledger.state.positions
            or self.ledger.state.applied_fills
            or len(initial_transactions) != 1
            or initial_transactions[0].transaction_type is not TransactionType.INITIAL_CAPITAL
            or self.ledger.available_cash != self.account.initial_capital
            or self.order_manager.orders
            or self.order_manager.fills
        ):
            raise ValueError("backtest must start from a fresh, empty simulated account")
        if self.account != self.ledger.account:
            raise ValueError("backtest account and ledger state must be identical")
        if manifest.execution_model is not ExecutionModel.NEXT_BAR_OPEN:
            raise ValueError("historical backtest requires the canonical next-bar-open model")
        if any(day.run_id != manifest.run_id for day in days):
            raise ValueError("daily proposal run identity differs from experiment manifest")
        if any(
            day.proposal.strategy_id != manifest.strategy_id
            or day.proposal.strategy_version != manifest.strategy_version
            or day.proposal.dataset_id != manifest.dataset_id
            or day.proposal.dataset_revision_id != manifest.dataset_revision_id
            or day.proposal.quote_currency != self.account.account_currency
            or not {item[0] for item in day.proposal.weights}.issubset(
                set(manifest.instrument_universe)
            )
            for day in days
        ):
            raise ValueError("daily proposal strategy or dataset provenance differs from manifest")
        timestamps = tuple(day.proposal.decision_ts_ns.value for day in days)
        if timestamps != tuple(sorted(set(timestamps))):
            raise ValueError("daily proposals must be unique and strictly time ordered")
        for index, day in enumerate(days):
            if day.proposal.eligible_execution_ts_ns != day.proposal.decision_ts_ns and (
                day.proposal.eligible_execution_ts_ns.value <= day.proposal.decision_ts_ns.value
            ):
                raise ValueError("delayed execution boundary must follow the decision boundary")
            if index > 0 and day.proposal.decision_ts_ns != days[index - 1].close_timestamp_ns:
                raise ValueError("daily backtest has a missing or overlapping UTC observation")
        scheduler_time = self.order_manager.scheduler.clock.current_time_ns
        if (
            scheduler_time is not None
            and scheduler_time.value > days[0].proposal.decision_ts_ns.value
        ):
            raise ValueError("scheduler clock is already beyond the first backtest decision")
        if self.account.creation_timestamp_ns.value > days[0].proposal.decision_ts_ns.value:
            raise ValueError("account creation occurs after the first strategy decision")
        if manifest.start_timestamp_ns.value > days[0].proposal.decision_ts_ns.value:
            raise ValueError("experiment start is later than the first replay decision")
        if manifest.end_timestamp_ns.value < days[-1].close_timestamp_ns.value:
            raise ValueError("experiment end precedes the final daily close")
        if any(
            day.execution_config.execution_model_id != self.order_manager.fill_model.model_id
            for day in days
        ):
            raise ValueError("daily execution configuration differs from the OMS fill model")
