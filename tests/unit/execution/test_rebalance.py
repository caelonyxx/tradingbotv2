"""Stage 6.2 deterministic rebalance planning and cash-scaling tests."""

from dataclasses import replace
from decimal import Decimal

import pytest

from momentum_research_lab.domain.enums import InstrumentStatus, OrderSide, SignalDirection
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    FillId,
    InstrumentId,
    OrderId,
    RunId,
    SourceId,
    StrategyId,
    VenueId,
)
from momentum_research_lab.domain.instruments import (
    InstrumentConstraints,
    InstrumentIdentity,
    InstrumentMetadataRecord,
)
from momentum_research_lab.domain.orders import Fill
from momentum_research_lab.domain.primitives import Currency, Money, Price, Quantity, TimestampNs
from momentum_research_lab.domain.signals import StrategySignal
from momentum_research_lab.execution.cash_constraints import scale_buy_intents
from momentum_research_lab.execution.config import ExecutionConfig
from momentum_research_lab.execution.errors import (
    InconsistentDecisionBoundaryError,
    InvalidProposalError,
    MissingExecutionPriceError,
)
from momentum_research_lab.execution.execution_batches import build_execution_batch
from momentum_research_lab.execution.planner import (
    RebalancePlanner,
    dataset_revision_reference,
)
from momentum_research_lab.execution.prices import DecisionPrice, ExecutionPrice
from momentum_research_lab.execution.rebalance import PlanningRejectionCode
from momentum_research_lab.features.validity import FeatureValidityStatus
from momentum_research_lab.portfolio.account import PortfolioAccount
from momentum_research_lab.portfolio.ledger import PortfolioLedger
from momentum_research_lab.portfolio.snapshots import build_snapshot
from momentum_research_lab.portfolio.valuation import ValuationMark
from momentum_research_lab.strategies.multi_instrument import (
    MultiInstrumentProposalEngine,
    TargetPortfolioProposal,
    UniverseInstrument,
)
from momentum_research_lab.strategies.results import StrategyDecision

DECISION = TimestampNs(1_000)
CUTOFF = TimestampNs(1_500)
EXECUTION = TimestampNs(86_400_000_000_000)
DATASET = DatasetId("daily-bars")
REVISION = DatasetRevisionId("revision-a")
STRATEGY = StrategyId("momentum_28d")
VENUE = VenueId("binance_spot")
USDT = Currency("USDT")
CONFIG_HASH = "a" * 64


def identity(symbol: str, base: str | None = None) -> InstrumentIdentity:
    base_code = base or symbol[:3]
    return InstrumentIdentity(
        InstrumentId(symbol),
        VENUE,
        f"{base_code}/USDT",
        Currency(base_code),
        USDT,
        f"{base_code}USDT",
    )


def metadata(
    item: InstrumentIdentity,
    *,
    status: InstrumentStatus = InstrumentStatus.ACTIVE,
    historical: bool = True,
    step: str | None = "0.1",
    minimum_quantity: str | None = "0.1",
    minimum_notional: str | None = "10",
    unknown_filters: tuple[str, ...] = (),
    valid_to: TimestampNs | None = None,
) -> InstrumentMetadataRecord:
    constraints = InstrumentConstraints(
        market_quantity_step=None if step is None else Quantity(Decimal(step)),
        market_minimum_quantity=(
            None if minimum_quantity is None else Quantity(Decimal(minimum_quantity))
        ),
        minimum_notional=(None if minimum_notional is None else Decimal(minimum_notional)),
        market_maximum_quantity=Quantity(Decimal("100000")),
    )
    return InstrumentMetadataRecord(
        instrument_id=item.instrument_id,
        valid_from_ns=TimestampNs(0),
        valid_to_ns=valid_to,
        as_of_ingest_ns=TimestampNs(100),
        revision_id=f"metadata-{item.instrument_id}",
        status=status,
        source_id=SourceId("fixture"),
        constraints=constraints,
        knowledge_ts_ns=TimestampNs(100),
        revision_seq=1,
        historical_evidence=historical,
        unknown_source_filters=unknown_filters,
        listing_at_ns=TimestampNs(0),
    )


def decision(item: InstrumentIdentity) -> StrategyDecision:
    signal = StrategySignal(
        strategy_id=STRATEGY,
        strategy_version="1.0.0",
        instrument_id=item.instrument_id,
        decision_ts_ns=DECISION,
        signal_direction=SignalDirection.LONG,
        valid=True,
        signal_value=None,
        source_feature_refs=("b" * 64,),
    )
    return StrategyDecision.create(
        strategy_id=STRATEGY,
        strategy_version="1.0.0",
        instrument_id=item.instrument_id,
        venue_id=VENUE,
        decision_ts_ns=DECISION,
        eligible_execution_ts_ns=EXECUTION,
        signal=signal,
        momentum_value=0.1,
        exact_sign=1,
        validity_status=FeatureValidityStatus.VALID,
        validity_reason_code=None,
        validity_reason=None,
        decision_reason="fixture",
        feature_result_id="b" * 64,
        dataset_id=DATASET,
        dataset_revision_id=REVISION,
        instrument_metadata_revision=f"metadata-{item.instrument_id}",
        universe_revision="universe-r1",
        parameter_hash="c" * 64,
        configuration_hash=CONFIG_HASH,
        causation_event_id=f"event-{item.instrument_id}",
    )


def make_proposal(
    items: tuple[InstrumentIdentity, ...],
) -> TargetPortfolioProposal:
    records = tuple(metadata(item) for item in items)
    outcome = MultiInstrumentProposalEngine().propose(
        tuple(
            UniverseInstrument(item, record) for item, record in zip(items, records, strict=True)
        ),
        tuple(decision(item) for item in items),
        instrument_failures=(),
        strategy_id=str(STRATEGY),
        strategy_version="1.0.0",
        decision_ts_ns=DECISION,
        snapshot_cutoff_ns=CUTOFF,
        eligible_execution_ts_ns=EXECUTION,
        dataset_id=str(DATASET),
        dataset_revision_id=str(REVISION),
        configuration_hash=CONFIG_HASH,
        universe_revision="universe-r1",
    )
    assert outcome.proposal is not None
    return outcome.proposal


class MetadataRegistry:
    def __init__(self, records: dict[InstrumentId, InstrumentMetadataRecord]) -> None:
        self.records = records

    def lookup(
        self,
        instrument_id: InstrumentId,
        *,
        valid_at_ns: TimestampNs,
        decision_ts_ns: TimestampNs,
        snapshot_cutoff_ns: TimestampNs,
    ) -> InstrumentMetadataRecord | None:
        del valid_at_ns, decision_ts_ns, snapshot_cutoff_ns
        return self.records.get(instrument_id)


def make_environment():
    btc = identity("BTCUSDT", "BTC")
    eth = identity("ETHUSDT", "ETH")
    items = (btc, eth)
    proposal = make_proposal(items)
    account = PortfolioAccount(
        "paper-6-2", USDT, Money(Decimal("10000"), USDT), TimestampNs(1), "d" * 64
    )
    ledger = PortfolioLedger(account)
    snapshot = build_snapshot(
        account,
        ledger.state,
        DECISION,
        {},
        dataset_revision_references=(dataset_revision_reference(DATASET, REVISION),),
    )
    prices = {
        btc.instrument_id: DecisionPrice(Price(Decimal("100")), DECISION, REVISION, "close-btc"),
        eth.instrument_id: DecisionPrice(Price(Decimal("50")), DECISION, REVISION, "close-eth"),
    }
    records = {item.instrument_id: metadata(item) for item in items}
    identities = {item.instrument_id: item for item in items}
    return proposal, account, snapshot, prices, MetadataRegistry(records), identities


def plan_default():
    proposal, account, snapshot, prices, registry, identities = make_environment()
    plan = RebalancePlanner().plan(
        proposal, account, snapshot, prices, registry, identities, RunId("run-1"), ExecutionConfig()
    )
    return proposal, account, snapshot, prices, registry, identities, plan


def test_planner_sizes_from_decision_close_and_schedules_next_open() -> None:
    proposal, _, _, _, _, _, plan = plan_default()
    assert len(plan.buy_intents) == 2
    assert plan.sell_intents == ()
    by_id = {str(item.instrument_id): item for item in plan.buy_intents}
    assert by_id["BTCUSDT"].requested_quantity.amount == Decimal("50")
    assert by_id["ETHUSDT"].requested_quantity.amount == Decimal("100")
    assert by_id["BTCUSDT"].decision_reference_price == Price(Decimal("100"))
    assert by_id["BTCUSDT"].decision_ts_ns == DECISION
    assert by_id["BTCUSDT"].eligible_execution_timestamp_ns == EXECUTION
    assert by_id["BTCUSDT"].dataset_revision_id == REVISION
    assert by_id["BTCUSDT"].proposal_id == proposal.proposal_id
    assert by_id["BTCUSDT"].idempotency_key == str(by_id["BTCUSDT"].order_id)


def test_planner_is_deterministic_and_canonically_ordered() -> None:
    *_, first = plan_default()
    *_, second = plan_default()
    assert first == second
    assert tuple(str(item.instrument_id) for item in first.buy_intents) == ("BTCUSDT", "ETHUSDT")


def test_future_or_wrong_revision_decision_price_is_rejected() -> None:
    proposal, account, snapshot, prices, registry, identities = make_environment()
    btc_id = InstrumentId("BTCUSDT")
    future = dict(prices)
    future[btc_id] = DecisionPrice(Price(Decimal("100")), TimestampNs(1001), REVISION, "future")
    with pytest.raises(InconsistentDecisionBoundaryError, match="timestamp mismatch"):
        RebalancePlanner().plan(
            proposal,
            account,
            snapshot,
            future,
            registry,
            identities,
            RunId("run-1"),
            ExecutionConfig(),
        )
    wrong_revision = dict(prices)
    wrong_revision[btc_id] = DecisionPrice(
        Price(Decimal("100")), DECISION, DatasetRevisionId("revision-b"), "wrong-revision"
    )
    with pytest.raises(InconsistentDecisionBoundaryError, match="revision mismatch"):
        RebalancePlanner().plan(
            proposal,
            account,
            snapshot,
            wrong_revision,
            registry,
            identities,
            RunId("run-1"),
            ExecutionConfig(),
        )


def test_metadata_failures_are_isolated_per_instrument() -> None:
    proposal, account, snapshot, prices, registry, identities = make_environment()
    registry.records.pop(InstrumentId("BTCUSDT"))
    plan = RebalancePlanner().plan(
        proposal, account, snapshot, prices, registry, identities, RunId("run-1"), ExecutionConfig()
    )
    assert tuple(item.instrument_id for item in plan.buy_intents) == (InstrumentId("ETHUSDT"),)
    assert plan.rejections[0].code is PlanningRejectionCode.UNKNOWN_HISTORICAL_CONSTRAINTS


def test_inactive_and_unknown_historical_constraints_are_rejected() -> None:
    proposal, account, snapshot, prices, registry, identities = make_environment()
    btc_id = InstrumentId("BTCUSDT")
    registry.records[btc_id] = metadata(identities[btc_id], status=InstrumentStatus.HALTED)
    plan = RebalancePlanner().plan(
        proposal, account, snapshot, prices, registry, identities, RunId("run-1"), ExecutionConfig()
    )
    assert any(item.code is PlanningRejectionCode.INACTIVE_INSTRUMENT for item in plan.rejections)
    registry.records[btc_id] = metadata(identities[btc_id], historical=False)
    plan = RebalancePlanner().plan(
        proposal, account, snapshot, prices, registry, identities, RunId("run-1"), ExecutionConfig()
    )
    assert any(
        item.code is PlanningRejectionCode.UNKNOWN_HISTORICAL_CONSTRAINTS
        for item in plan.rejections
    )


def test_missing_quantity_step_and_below_minimum_notional_are_rejected() -> None:
    proposal, account, snapshot, prices, registry, identities = make_environment()
    btc_id = InstrumentId("BTCUSDT")
    registry.records[btc_id] = metadata(identities[btc_id], step=None)
    plan = RebalancePlanner().plan(
        proposal, account, snapshot, prices, registry, identities, RunId("run-1"), ExecutionConfig()
    )
    assert any(
        item.code is PlanningRejectionCode.UNKNOWN_HISTORICAL_CONSTRAINTS
        for item in plan.rejections
    )
    registry.records[btc_id] = metadata(identities[btc_id], minimum_notional="6000")
    plan = RebalancePlanner().plan(
        proposal, account, snapshot, prices, registry, identities, RunId("run-1"), ExecutionConfig()
    )
    assert any(
        item.code is PlanningRejectionCode.BELOW_MINIMUM_NOTIONAL for item in plan.rejections
    )


def test_snapshot_must_match_proposal_decision_boundary_and_revision() -> None:
    proposal, account, snapshot, prices, registry, identities = make_environment()
    stale = build_snapshot(
        account,
        PortfolioLedger(account).state,
        TimestampNs(999),
        {},
        dataset_revision_references=(dataset_revision_reference(DATASET, REVISION),),
    )
    with pytest.raises(InconsistentDecisionBoundaryError, match="timestamps differ"):
        RebalancePlanner().plan(
            proposal,
            account,
            stale,
            prices,
            registry,
            identities,
            RunId("run-1"),
            ExecutionConfig(),
        )
    wrong_revision = build_snapshot(
        account,
        snapshot_to_state(account),
        DECISION,
        {},
        dataset_revision_references=("daily-bars:revision-b",),
    )
    with pytest.raises(InconsistentDecisionBoundaryError, match="dataset revision"):
        RebalancePlanner().plan(
            proposal,
            account,
            wrong_revision,
            prices,
            registry,
            identities,
            RunId("run-1"),
            ExecutionConfig(),
        )


def snapshot_to_state(account: PortfolioAccount):
    return PortfolioLedger(account).state


def test_proportional_buy_scaling_preserves_cash_and_is_deterministic() -> None:
    _, _, _, _, _, _, plan = plan_default()
    prices = {
        InstrumentId("BTCUSDT"): ExecutionPrice(
            Price(Decimal("110")), EXECUTION, REVISION, "open-btc"
        ),
        InstrumentId("ETHUSDT"): ExecutionPrice(
            Price(Decimal("55")), EXECUTION, REVISION, "open-eth"
        ),
    }
    cash = Money(Decimal("5000"), USDT)
    batch, scaling = build_execution_batch(plan, cash, prices, ExecutionConfig())
    second, second_scaling = build_execution_batch(plan, cash, prices, ExecutionConfig())
    assert batch.batch_id == second.batch_id
    assert scaling == second_scaling
    assert Decimal(0) < scaling.scaling_factor < Decimal(1)
    assert scaling.required_cash <= cash.amount
    assert scaling.residual_cash == cash.amount - scaling.required_cash
    assert len(scaling.scaled_buy_intents) == 2
    assert all(
        scaled.requested_quantity.amount < original.requested_quantity.amount
        for original, scaled in zip(
            scaling.original_buy_intents, scaling.scaled_buy_intents, strict=True
        )
    )
    assert all(value > 0 for _, value in scaling.discarded_quantities)
    assert batch.original_buy_intents == plan.buy_intents
    assert batch.scaled_buy_intents == scaling.scaled_buy_intents


def test_cash_scaling_preserves_full_quantities_when_fully_funded() -> None:
    _, _, _, _, _, _, plan = plan_default()
    prices = {
        InstrumentId("BTCUSDT"): ExecutionPrice(
            Price(Decimal("100")), EXECUTION, REVISION, "open-btc"
        ),
        InstrumentId("ETHUSDT"): ExecutionPrice(
            Price(Decimal("50")), EXECUTION, REVISION, "open-eth"
        ),
    }
    result = scale_buy_intents(
        plan.buy_intents, Money(Decimal("20000"), USDT), prices, ExecutionConfig()
    )
    assert result.scaling_factor == Decimal(1)
    assert result.scaled_buy_intents == plan.buy_intents
    assert result.residual_cash > 0


def test_cash_scaling_rejects_zero_affordable_quantity_and_missing_open() -> None:
    _, _, _, _, _, _, plan = plan_default()
    prices = {
        InstrumentId("BTCUSDT"): ExecutionPrice(
            Price(Decimal("100")), EXECUTION, REVISION, "open-btc"
        ),
        InstrumentId("ETHUSDT"): ExecutionPrice(
            Price(Decimal("50")), EXECUTION, REVISION, "open-eth"
        ),
    }
    result = scale_buy_intents(
        plan.buy_intents, Money(Decimal("0"), USDT), prices, ExecutionConfig()
    )
    assert result.scaling_factor == 0
    assert result.scaled_buy_intents == ()
    assert len(result.rejected_buys) == 2
    assert all(
        item.code is PlanningRejectionCode.INSUFFICIENT_CASH for item in result.rejected_buys
    )
    with pytest.raises(MissingExecutionPriceError, match="missing eligible open price"):
        scale_buy_intents(plan.buy_intents, Money(Decimal("1000"), USDT), {}, ExecutionConfig())


def test_execution_batch_rejects_wrong_open_timestamp_or_revision() -> None:
    _, _, _, _, _, _, plan = plan_default()
    prices = {
        InstrumentId("BTCUSDT"): ExecutionPrice(
            Price(Decimal("100")), TimestampNs(2001), REVISION, "open-btc"
        ),
        InstrumentId("ETHUSDT"): ExecutionPrice(
            Price(Decimal("50")), EXECUTION, REVISION, "open-eth"
        ),
    }
    with pytest.raises(MissingExecutionPriceError, match="timestamp mismatch"):
        build_execution_batch(plan, Money(Decimal("10000"), USDT), prices, ExecutionConfig())
    prices[InstrumentId("BTCUSDT")] = ExecutionPrice(
        Price(Decimal("100")), EXECUTION, DatasetRevisionId("revision-b"), "wrong-revision"
    )
    with pytest.raises(MissingExecutionPriceError, match="revision mismatch"):
        build_execution_batch(plan, Money(Decimal("10000"), USDT), prices, ExecutionConfig())


def test_current_holding_missing_from_target_universe_gets_sell_intent() -> None:
    proposal, account, _, prices, registry, identities = make_environment()
    sol = identity("SOLUSDT", "SOL")
    sol_meta = metadata(sol)
    registry.records[sol.instrument_id] = sol_meta
    identities[sol.instrument_id] = sol
    ledger = PortfolioLedger(account)
    ledger.apply_fill(
        Fill(
            FillId("sol-buy"),
            OrderId("sol-order"),
            sol.instrument_id,
            OrderSide.BUY,
            Quantity(Decimal("1")),
            Price(Decimal("20")),
            Decimal(0),
            USDT,
            TimestampNs(10),
        ),
        sol,
        source_reference="fixture:sol-buy",
    )
    snapshot = build_snapshot(
        account,
        ledger.state,
        DECISION,
        {sol.instrument_id: ValuationMark(Price(Decimal("20")), DECISION, "close-sol")},
        dataset_revision_references=(dataset_revision_reference(DATASET, REVISION),),
    )
    prices[sol.instrument_id] = DecisionPrice(Price(Decimal("20")), DECISION, REVISION, "close-sol")
    plan = RebalancePlanner().plan(
        proposal, account, snapshot, prices, registry, identities, RunId("run-1"), ExecutionConfig()
    )
    assert len(plan.sell_intents) == 1
    assert plan.sell_intents[0].instrument_id == sol.instrument_id
    assert plan.sell_intents[0].side is OrderSide.SELL
    assert tuple(str(item.instrument_id) for item in plan.buy_intents) == ("BTCUSDT", "ETHUSDT")


def test_quantity_sizing_rounds_down_to_historical_market_step() -> None:
    proposal, account, snapshot, prices, registry, identities = make_environment()
    btc_id = InstrumentId("BTCUSDT")
    registry.records[btc_id] = metadata(identities[btc_id], step="0.3", minimum_quantity="0.3")
    plan = RebalancePlanner().plan(
        proposal, account, snapshot, prices, registry, identities, RunId("run-1"), ExecutionConfig()
    )
    btc_order = next(item for item in plan.buy_intents if item.instrument_id == btc_id)
    assert btc_order.target_quantity is not None
    assert btc_order.target_quantity.amount == Decimal("49.8")
    assert btc_order.requested_quantity.amount == Decimal("49.8")


def test_execution_batch_preserves_sell_first_ordering() -> None:
    proposal, account, _, prices, registry, identities = make_environment()
    sol = identity("SOLUSDT", "SOL")
    registry.records[sol.instrument_id] = metadata(sol)
    identities[sol.instrument_id] = sol
    ledger = PortfolioLedger(account)
    ledger.apply_fill(
        Fill(
            FillId("sell-first-sol"),
            OrderId("sell-first-order"),
            sol.instrument_id,
            OrderSide.BUY,
            Quantity(Decimal("1")),
            Price(Decimal("20")),
            Decimal(0),
            USDT,
            TimestampNs(10),
        ),
        sol,
        source_reference="fixture:sell-first",
    )
    snapshot = build_snapshot(
        account,
        ledger.state,
        DECISION,
        {sol.instrument_id: ValuationMark(Price(Decimal("20")), DECISION, "close-sol")},
        dataset_revision_references=(dataset_revision_reference(DATASET, REVISION),),
    )
    prices[sol.instrument_id] = DecisionPrice(Price(Decimal("20")), DECISION, REVISION, "close-sol")
    plan = RebalancePlanner().plan(
        proposal, account, snapshot, prices, registry, identities, RunId("run-1"), ExecutionConfig()
    )
    open_prices = {
        InstrumentId("BTCUSDT"): ExecutionPrice(
            Price(Decimal("100")), EXECUTION, REVISION, "open-btc"
        ),
        InstrumentId("ETHUSDT"): ExecutionPrice(
            Price(Decimal("50")), EXECUTION, REVISION, "open-eth"
        ),
        sol.instrument_id: ExecutionPrice(Price(Decimal("20")), EXECUTION, REVISION, "open-sol"),
    }
    batch, _ = build_execution_batch(
        plan, Money(Decimal("10000"), USDT), open_prices, ExecutionConfig()
    )
    assert tuple(item.side for item in batch.ordered_sell_intents) == (OrderSide.SELL,)
    assert batch.ordered_sell_intents[0].instrument_id == sol.instrument_id
    assert batch.eligible_sell_intents == batch.ordered_sell_intents
    assert batch.sell_rejections == ()
    assert tuple(item.side for item in batch.scaled_buy_intents) == (OrderSide.BUY, OrderSide.BUY)

    gap_prices = dict(open_prices)
    gap_prices[sol.instrument_id] = ExecutionPrice(
        Price(Decimal("5")), EXECUTION, REVISION, "open-sol-gap"
    )
    gap_batch, _ = build_execution_batch(
        plan, Money(Decimal("10000"), USDT), gap_prices, ExecutionConfig()
    )
    assert gap_batch.eligible_sell_intents == ()
    assert gap_batch.sell_rejections[0].code is PlanningRejectionCode.BELOW_MINIMUM_NOTIONAL


def test_execution_boundary_rechecks_minimum_notional_after_price_gap() -> None:
    proposal, account, snapshot, prices, registry, identities = make_environment()
    btc_id = InstrumentId("BTCUSDT")
    registry.records[btc_id] = metadata(identities[btc_id], minimum_notional="4000")
    plan = RebalancePlanner().plan(
        proposal, account, snapshot, prices, registry, identities, RunId("run-1"), ExecutionConfig()
    )
    open_prices = {
        btc_id: ExecutionPrice(Price(Decimal("70")), EXECUTION, REVISION, "open-btc-gap"),
        InstrumentId("ETHUSDT"): ExecutionPrice(
            Price(Decimal("50")), EXECUTION, REVISION, "open-eth"
        ),
    }
    batch, scaling = build_execution_batch(
        plan, Money(Decimal("10000"), USDT), open_prices, ExecutionConfig()
    )
    assert any(
        item.instrument_id == btc_id and item.code is PlanningRejectionCode.BELOW_MINIMUM_NOTIONAL
        for item in scaling.rejected_buys
    )
    assert all(item.instrument_id != btc_id for item in batch.scaled_buy_intents)


def test_planner_rejects_metadata_not_valid_at_next_open() -> None:
    proposal, account, snapshot, prices, registry, identities = make_environment()
    btc_id = InstrumentId("BTCUSDT")
    registry.records[btc_id] = metadata(identities[btc_id], valid_to=TimestampNs(EXECUTION.value))
    plan = RebalancePlanner().plan(
        proposal, account, snapshot, prices, registry, identities, RunId("run-1"), ExecutionConfig()
    )
    assert any(
        item.instrument_id == btc_id
        and item.code is PlanningRejectionCode.UNKNOWN_HISTORICAL_CONSTRAINTS
        for item in plan.rejections
    )


def test_no_change_target_creates_no_orders() -> None:
    proposal, account, _, prices, registry, identities = make_environment()
    ledger = PortfolioLedger(account)
    for symbol, quantity, price in (("BTCUSDT", "50", "100"), ("ETHUSDT", "100", "50")):
        item = identities[InstrumentId(symbol)]
        ledger.apply_fill(
            Fill(
                FillId(f"aligned-{symbol}"),
                OrderId(f"aligned-order-{symbol}"),
                item.instrument_id,
                OrderSide.BUY,
                Quantity(Decimal(quantity)),
                Price(Decimal(price)),
                Decimal(0),
                USDT,
                TimestampNs(10),
            ),
            item,
            source_reference=f"fixture:aligned:{symbol}",
        )
    snapshot = build_snapshot(
        account,
        ledger.state,
        DECISION,
        {
            InstrumentId("BTCUSDT"): ValuationMark(Price(Decimal("100")), DECISION, "close-btc"),
            InstrumentId("ETHUSDT"): ValuationMark(Price(Decimal("50")), DECISION, "close-eth"),
        },
        dataset_revision_references=(dataset_revision_reference(DATASET, REVISION),),
    )
    plan = RebalancePlanner().plan(
        proposal, account, snapshot, prices, registry, identities, RunId("run-1"), ExecutionConfig()
    )
    assert plan.sell_intents == ()
    assert plan.buy_intents == ()


def test_partial_reduction_creates_sell_and_keeps_other_buy() -> None:
    proposal, account, _, prices, registry, identities = make_environment()
    btc = identities[InstrumentId("BTCUSDT")]
    ledger = PortfolioLedger(account)
    ledger.apply_fill(
        Fill(
            FillId("btc-overweight"),
            OrderId("btc-overweight-order"),
            btc.instrument_id,
            OrderSide.BUY,
            Quantity(Decimal("60")),
            Price(Decimal("100")),
            Decimal(0),
            USDT,
            TimestampNs(10),
        ),
        btc,
        source_reference="fixture:btc-overweight",
    )
    snapshot = build_snapshot(
        account,
        ledger.state,
        DECISION,
        {btc.instrument_id: ValuationMark(Price(Decimal("100")), DECISION, "close-btc")},
        dataset_revision_references=(dataset_revision_reference(DATASET, REVISION),),
    )
    plan = RebalancePlanner().plan(
        proposal, account, snapshot, prices, registry, identities, RunId("run-1"), ExecutionConfig()
    )
    assert len(plan.sell_intents) == 1
    assert plan.sell_intents[0].instrument_id == btc.instrument_id
    assert plan.sell_intents[0].requested_quantity.amount == Decimal("10")
    assert tuple(item.instrument_id for item in plan.buy_intents) == (InstrumentId("ETHUSDT"),)


@pytest.mark.parametrize(
    "kwargs,error",
    [
        ({"execution_model_id": ""}, ValueError),
        ({"commission_bps": 1.0}, TypeError),
        ({"commission_bps": Decimal("-1")}, ValueError),
        ({"slippage_bps": Decimal("10000")}, ValueError),
    ],
)
def test_execution_config_rejects_invalid_assumptions(kwargs, error) -> None:
    with pytest.raises(error):
        ExecutionConfig(**kwargs)


def test_price_references_require_source_event_identity() -> None:
    with pytest.raises(ValueError, match="source event"):
        DecisionPrice(Price(Decimal("1")), DECISION, REVISION, "")
    with pytest.raises(ValueError, match="market-data event"):
        ExecutionPrice(Price(Decimal("1")), EXECUTION, REVISION, "")


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("minimum quantity", PlanningRejectionCode.BELOW_MINIMUM_QUANTITY),
        ("minimum notional", PlanningRejectionCode.BELOW_MINIMUM_NOTIONAL),
        ("maximum quantity", PlanningRejectionCode.ABOVE_MAXIMUM_QUANTITY),
        ("maximum notional", PlanningRejectionCode.ABOVE_MAXIMUM_NOTIONAL),
        ("step mismatch", PlanningRejectionCode.INVALID_QUANTITY_STEP),
    ],
)
def test_constraint_rejection_maps_each_historical_filter(reason, expected) -> None:
    from momentum_research_lab.execution.planner import _constraint_rejection

    rejection = _constraint_rejection(InstrumentId("BTCUSDT"), reason, "metadata-r1")
    assert rejection.code is expected
    assert rejection.metadata_revision_id == "metadata-r1"


def test_planning_rejection_requires_a_reason() -> None:
    from momentum_research_lab.execution.rebalance import PlanningRejection

    with pytest.raises(ValueError, match="requires a reason"):
        PlanningRejection(InstrumentId("BTCUSDT"), PlanningRejectionCode.INVALID_INSTRUMENT, " ")


def test_precision_helpers_reject_invalid_inputs_and_constraints() -> None:
    from momentum_research_lab.execution.errors import UnsupportedHistoricalConstraintsError
    from momentum_research_lab.execution.precision import (
        MarketOrderConstraints,
        resolve_market_constraints,
        round_down_to_step,
        validate_market_order,
    )

    with pytest.raises(ValueError):
        round_down_to_step(Decimal("-1"), Decimal("0.1"))
    with pytest.raises(ValueError):
        round_down_to_step(Decimal("1"), Decimal("0"))
    item = identity("BTCUSDT", "BTC")
    with pytest.raises(UnsupportedHistoricalConstraintsError, match="historical validity"):
        resolve_market_constraints(metadata(item, historical=False))
    with pytest.raises(UnsupportedHistoricalConstraintsError, match="unknown mandatory"):
        resolve_market_constraints(metadata(item, unknown_filters=("MARKET_LOT_SIZE",)))
    with pytest.raises(UnsupportedHistoricalConstraintsError, match="quantity step"):
        resolve_market_constraints(metadata(item, step=None))
    with pytest.raises(UnsupportedHistoricalConstraintsError, match="mandatory historical"):
        resolve_market_constraints(metadata(item, minimum_quantity=None))
    with pytest.raises(UnsupportedHistoricalConstraintsError, match="mandatory historical"):
        resolve_market_constraints(metadata(item, minimum_notional=None))
    constraints = MarketOrderConstraints(
        Decimal("0.1"), Decimal("1"), Decimal("10"), Decimal("100"), Decimal("500")
    )
    price = Price(Decimal("10"))
    assert validate_market_order(Decimal("0"), price, constraints) == "quantity must be positive"
    assert "minimum quantity" in validate_market_order(Decimal("0.5"), price, constraints)
    assert "maximum quantity" in validate_market_order(Decimal("11"), price, constraints)
    assert "minimum notional" in validate_market_order(Decimal("1"), price, constraints)
    maximum_notional = MarketOrderConstraints(
        Decimal("0.1"), Decimal("1"), Decimal("100"), None, Decimal("50")
    )
    assert "maximum notional" in validate_market_order(Decimal("10"), price, maximum_notional)
    assert validate_market_order(Decimal("10"), price, constraints) is None


def test_planner_isolates_missing_identity_wrong_identity_and_missing_close() -> None:
    proposal, account, snapshot, prices, registry, identities = make_environment()
    btc_id = InstrumentId("BTCUSDT")
    missing_identity = dict(identities)
    missing_identity.pop(btc_id)
    plan = RebalancePlanner().plan(
        proposal,
        account,
        snapshot,
        prices,
        registry,
        missing_identity,
        RunId("run-1"),
        ExecutionConfig(),
    )
    assert any(item.code is PlanningRejectionCode.INVALID_INSTRUMENT for item in plan.rejections)
    wrong_identity = dict(identities)
    wrong_identity[btc_id] = identity("OTHERUSDT", "OTH")
    plan = RebalancePlanner().plan(
        proposal,
        account,
        snapshot,
        prices,
        registry,
        wrong_identity,
        RunId("run-1"),
        ExecutionConfig(),
    )
    assert any(item.code is PlanningRejectionCode.INVALID_INSTRUMENT for item in plan.rejections)
    missing_price = dict(prices)
    missing_price.pop(btc_id)
    plan = RebalancePlanner().plan(
        proposal,
        account,
        snapshot,
        missing_price,
        registry,
        identities,
        RunId("run-1"),
        ExecutionConfig(),
    )
    assert any(
        item.code is PlanningRejectionCode.MISSING_DECISION_PRICE for item in plan.rejections
    )


@pytest.mark.parametrize(
    "changed",
    [
        {"retracted": True},
        {"knowledge_ts_ns": None},
        {"knowledge_ts_ns": TimestampNs(1_001)},
        {"as_of_ingest_ns": TimestampNs(1_501)},
        {"valid_from_ns": TimestampNs(86_400_000_000_001)},
        {"valid_to_ns": EXECUTION},
        {"listing_at_ns": TimestampNs(86_400_000_000_001)},
        {"delisted_at_ns": EXECUTION},
    ],
)
def test_planner_rejects_metadata_outside_pit_or_execution_validity(changed) -> None:
    proposal, account, snapshot, prices, registry, identities = make_environment()
    btc_id = InstrumentId("BTCUSDT")
    registry.records[btc_id] = replace(registry.records[btc_id], **changed)
    plan = RebalancePlanner().plan(
        proposal,
        account,
        snapshot,
        prices,
        registry,
        identities,
        RunId("run-1"),
        ExecutionConfig(),
    )
    assert any(
        item.instrument_id == btc_id
        and item.code
        in (
            PlanningRejectionCode.UNKNOWN_HISTORICAL_CONSTRAINTS,
            PlanningRejectionCode.INACTIVE_INSTRUMENT,
        )
        for item in plan.rejections
    )


def test_planner_rejects_unknown_mandatory_filter() -> None:
    proposal, account, snapshot, prices, registry, identities = make_environment()
    btc_id = InstrumentId("BTCUSDT")
    registry.records[btc_id] = metadata(identities[btc_id], unknown_filters=("NOTIONAL",))
    plan = RebalancePlanner().plan(
        proposal,
        account,
        snapshot,
        prices,
        registry,
        identities,
        RunId("run-1"),
        ExecutionConfig(),
    )
    assert any(
        item.code is PlanningRejectionCode.UNKNOWN_HISTORICAL_CONSTRAINTS
        for item in plan.rejections
    )
    registry.records[btc_id] = replace(
        metadata(identities[btc_id]),
        constraints=InstrumentConstraints(
            market_quantity_step=Quantity(Decimal("0.1")),
            market_minimum_quantity=Quantity(Decimal("0.1")),
            market_maximum_quantity=Quantity(Decimal("1")),
            minimum_notional=Decimal("10"),
            maximum_notional=Decimal("20"),
        ),
    )
    plan = RebalancePlanner().plan(
        proposal,
        account,
        snapshot,
        prices,
        registry,
        identities,
        RunId("run-1"),
        ExecutionConfig(),
    )
    assert any(
        item.code is PlanningRejectionCode.ABOVE_MAXIMUM_QUANTITY for item in plan.rejections
    )


@pytest.mark.parametrize(
    "mutation,error",
    [
        ("invalid_proposal", InvalidProposalError),
        ("closed_account", InvalidProposalError),
        ("quote_currency", InconsistentDecisionBoundaryError),
        ("cash_currency", InconsistentDecisionBoundaryError),
        ("nav_currency", InconsistentDecisionBoundaryError),
        ("timestamp", InconsistentDecisionBoundaryError),
        ("eligibility", InconsistentDecisionBoundaryError),
        ("stale_valuation", InconsistentDecisionBoundaryError),
        ("revision", InconsistentDecisionBoundaryError),
        ("zero_nav", InconsistentDecisionBoundaryError),
    ],
)
def test_planner_rejects_inconsistent_global_inputs(mutation, error) -> None:
    from momentum_research_lab.portfolio.account import AccountStatus
    from momentum_research_lab.portfolio.cash import CashState

    proposal, account, snapshot, prices, registry, identities = make_environment()
    if mutation == "invalid_proposal":
        object.__setattr__(proposal, "proposal_validity", "INVALID")
    elif mutation == "closed_account":
        account = replace(account, status=AccountStatus.CLOSED)
    elif mutation == "quote_currency":
        object.__setattr__(proposal, "quote_currency", Currency("USD"))
    elif mutation == "cash_currency":
        snapshot = replace(snapshot, cash=CashState(Currency("USD"), Decimal("10000")))
    elif mutation == "nav_currency":
        snapshot = replace(snapshot, nav=Money(Decimal("10000"), Currency("USD")))
    elif mutation == "timestamp":
        snapshot = replace(snapshot, timestamp_ns=TimestampNs(999))
    elif mutation == "eligibility":
        object.__setattr__(
            proposal,
            "eligible_execution_ts_ns",
            TimestampNs(2 * 86_400_000_000_000),
        )
    elif mutation == "stale_valuation":
        snapshot = replace(snapshot, valuation_status="STALE_INDICATIVE")
    elif mutation == "revision":
        snapshot = replace(snapshot, dataset_revision_references=("daily-bars:revision-b",))
    else:
        snapshot = replace(snapshot, nav=Money(Decimal(0), USDT))
    with pytest.raises(error):
        RebalancePlanner().plan(
            proposal,
            account,
            snapshot,
            prices,
            registry,
            identities,
            RunId("run-1"),
            ExecutionConfig(),
        )


def test_cash_scaling_rejects_negative_cash_non_buy_and_missing_step() -> None:
    from momentum_research_lab.execution.cash_constraints import scale_buy_intents

    _, _, _, _, _, _, plan = plan_default()
    execution_prices = {
        intent.instrument_id: ExecutionPrice(
            Price(Decimal("100")), EXECUTION, REVISION, f"open-{intent.instrument_id}"
        )
        for intent in plan.buy_intents
    }
    with pytest.raises(ValueError, match="nonnegative"):
        scale_buy_intents(
            plan.buy_intents,
            Money(Decimal("-1"), USDT),
            execution_prices,
            ExecutionConfig(),
        )
    sell_intent = replace(plan.buy_intents[0], side=OrderSide.SELL)
    with pytest.raises(ValueError, match="buy intents only"):
        scale_buy_intents(
            (sell_intent,),
            Money(Decimal("1000"), USDT),
            execution_prices,
            ExecutionConfig(),
        )
    no_step = replace(plan.buy_intents[0], quantity_step=None)
    with pytest.raises(ValueError, match="quantity step"):
        scale_buy_intents(
            (no_step,),
            Money(Decimal("1000"), USDT),
            execution_prices,
            ExecutionConfig(),
        )


def test_cash_scaling_classifies_all_rejection_reasons_and_empty_batch() -> None:
    from momentum_research_lab.execution.cash_constraints import _rejection_code, scale_buy_intents

    assert _rejection_code("maximum quantity") is PlanningRejectionCode.ABOVE_MAXIMUM_QUANTITY
    assert _rejection_code("maximum notional") is PlanningRejectionCode.ABOVE_MAXIMUM_NOTIONAL
    assert _rejection_code("minimum notional") is PlanningRejectionCode.BELOW_MINIMUM_NOTIONAL
    assert _rejection_code("insufficient cash") is PlanningRejectionCode.INSUFFICIENT_CASH
    assert _rejection_code("invalid step") is PlanningRejectionCode.INVALID_QUANTITY_STEP
    empty = scale_buy_intents((), Money(Decimal("10"), USDT), {}, ExecutionConfig())
    assert empty.scaling_factor == Decimal(1)
    assert empty.required_cash == Decimal(0)
    assert empty.residual_cash == Decimal("10")


def test_execution_batch_rejects_currency_and_missing_price() -> None:
    _, _, _, _, _, _, plan = plan_default()
    with pytest.raises(ValueError, match="currency"):
        build_execution_batch(plan, Money(Decimal("10000"), Currency("USD")), {}, ExecutionConfig())
    with pytest.raises(MissingExecutionPriceError, match="missing eligible"):
        build_execution_batch(plan, Money(Decimal("10000"), USDT), {}, ExecutionConfig())


def test_rebalance_plan_validates_order_identity_and_decision_values() -> None:
    _, _, _, _, _, _, plan = plan_default()
    with pytest.raises(ValueError, match="phase-order authorization"):
        replace(plan, eligible_execution_ts_ns=plan.decision_ts_ns)
    same_boundary = replace(
        plan,
        eligible_execution_ts_ns=plan.decision_ts_ns,
        same_timestamp_phase_ordered=True,
    )
    assert same_boundary.same_timestamp_phase_ordered
    with pytest.raises(ValueError, match="account and dataset"):
        replace(plan, account_id="")
    with pytest.raises(ValueError, match="SHA-256"):
        replace(plan, plan_id="bad")
    with pytest.raises(ValueError, match="NAV"):
        replace(plan, decision_nav=Decimal(0))
    reversed_sells = tuple(
        replace(item, side=OrderSide.SELL) for item in reversed(plan.buy_intents)
    )
    with pytest.raises(ValueError, match="canonically ordered"):
        replace(plan, sell_intents=reversed_sells, buy_intents=())
    duplicate = (reversed_sells[0], reversed_sells[0])
    with pytest.raises(ValueError, match="unique"):
        replace(plan, sell_intents=duplicate, buy_intents=())
    opposing = replace(plan.buy_intents[0], side=OrderSide.SELL)
    with pytest.raises(ValueError, match="opposing"):
        replace(plan, sell_intents=(opposing,), buy_intents=(plan.buy_intents[0],))


def test_dataset_revision_reference_is_canonical() -> None:
    assert dataset_revision_reference(DATASET, REVISION) == "daily-bars:revision-a"


def test_sizing_helpers_reject_invalid_target_and_current_quantities() -> None:
    from momentum_research_lab.execution.sizing import order_delta, target_quantity

    with pytest.raises(ValueError, match="target weight"):
        target_quantity(Decimal("-0.1"), Decimal("100"), Price(Decimal("10")), Decimal("0.1"))
    with pytest.raises(ValueError, match="NAV"):
        target_quantity(Decimal("0.5"), Decimal("0"), Price(Decimal("10")), Decimal("0.1"))
    with pytest.raises(ValueError, match="target and current"):
        order_delta(Decimal("1"), Decimal("-1"), Decimal("0.1"))


def test_same_timestamp_plan_and_execution_batch_markers_fail_closed() -> None:
    _, _, _, _, _, _, plan = plan_default()
    with pytest.raises(TypeError, match="must be boolean"):
        replace(plan, same_timestamp_phase_ordered=1)
    with pytest.raises(ValueError, match="cannot precede"):
        replace(plan, eligible_execution_ts_ns=TimestampNs(plan.decision_ts_ns.value - 1))
    prices = {
        intent.instrument_id: ExecutionPrice(
            Price(Decimal("100")), EXECUTION, REVISION, f"open-{intent.instrument_id}"
        )
        for intent in plan.buy_intents
    }
    batch, _ = build_execution_batch(
        plan, Money(Decimal("10000"), USDT), prices, ExecutionConfig()
    )
    with pytest.raises(TypeError, match="must be boolean"):
        replace(batch, same_timestamp_phase_ordered=1)
    with pytest.raises(ValueError, match="cannot execute before"):
        replace(batch, decision_timestamp_ns=batch.execution_timestamp_ns + 1)
    with pytest.raises(ValueError, match="phase-order authorization"):
        replace(batch, same_timestamp_phase_ordered=True)


@pytest.mark.parametrize(
    ("mutation", "expected"),
    [
        ("missing_step", PlanningRejectionCode.INVALID_QUANTITY_STEP),
        ("below_minimum_quantity", PlanningRejectionCode.BELOW_MINIMUM_QUANTITY),
        ("below_minimum_notional", PlanningRejectionCode.BELOW_MINIMUM_NOTIONAL),
        ("above_maximum_quantity", PlanningRejectionCode.ABOVE_MAXIMUM_QUANTITY),
        ("above_maximum_notional", PlanningRejectionCode.ABOVE_MAXIMUM_NOTIONAL),
    ],
)
def test_sell_batch_rejection_classification_remains_exhaustive(mutation, expected) -> None:
    _, _, _, _, _, _, plan = plan_default()
    base = plan.buy_intents[0]
    changes = {
        "missing_step": {"quantity_step": None},
        "below_minimum_quantity": {
            "requested_quantity": Quantity(Decimal("0.05")),
            "minimum_quantity": Quantity(Decimal("0.1")),
        },
        "below_minimum_notional": {
            "requested_quantity": Quantity(Decimal("0.1")),
            "minimum_notional": Decimal("100"),
        },
        "above_maximum_quantity": {
            "requested_quantity": Quantity(Decimal("100001")),
            "maximum_quantity": Quantity(Decimal("100000")),
        },
        "above_maximum_notional": {
            "requested_quantity": Quantity(Decimal("2")),
            "maximum_notional": Decimal("100"),
        },
    }
    sell = replace(base, side=OrderSide.SELL, **changes[mutation])
    sell_plan = replace(plan, sell_intents=(sell,), buy_intents=())
    price = ExecutionPrice(
        Price(Decimal("100")), EXECUTION, REVISION, f"sell-open-{sell.instrument_id}"
    )
    batch, _ = build_execution_batch(
        sell_plan,
        Money(Decimal("10000"), USDT),
        {sell.instrument_id: price},
        ExecutionConfig(),
    )
    assert batch.eligible_sell_intents == ()
    assert len(batch.sell_rejections) == 1
    assert batch.sell_rejections[0].code is expected
