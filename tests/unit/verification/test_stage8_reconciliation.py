"""Stage 8.3 independent accounting and cross-stage reconciliation tests."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace

import pytest

from momentum_research_lab.domain.enums import OrderSide, OrderType
from momentum_research_lab.domain.identifiers import (
    DatasetRevisionId,
    FillId,
    InstrumentId,
    OrderId,
    RunId,
    StrategyId,
    VenueId,
)
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.domain.orders import Fill, OrderIntent
from momentum_research_lab.domain.primitives import (
    Currency,
    Money,
    PortfolioWeight,
    Price,
    Quantity,
    TimestampNs,
)
from momentum_research_lab.execution.oms.models import (
    LifecycleEvent,
    OrderRecord,
    OrderState,
    OrderTransition,
)
from momentum_research_lab.optimization.validation import RiskDecision
from momentum_research_lab.portfolio.account import PortfolioAccount
from momentum_research_lab.portfolio.journal import LedgerJournalSnapshot
from momentum_research_lab.portfolio.ledger import PortfolioLedger
from momentum_research_lab.portfolio.snapshots import build_snapshot
from momentum_research_lab.portfolio.valuation import ValuationMark
from momentum_research_lab.verification.reconciliation import (
    AccountingInvariantId,
    AccountingInvariantRegistry,
    CrossStageReconciliationEngine,
    InvariantDefinition,
    InvariantResult,
    InvariantSeverity,
    InvariantStatus,
    ReconciliationEvidence,
    ReconciliationReport,
)

ACCOUNT_CURRENCY = Currency("USDT")
BASE_CURRENCY = Currency("BTC")
INSTRUMENT = InstrumentId("BTCUSDT")
VENUE = VenueId("binance_spot")
STRATEGY = StrategyId("momentum-28d")
ORDER_ID = OrderId("stage8-order-1")
FILL_ID = FillId("stage8-fill-1")
CONFIG_HASH = "a" * 64
PROPOSAL_ID = "b" * 64
DATASET_REVISION = DatasetRevisionId("stage8-revision-1")


def make_accounting_evidence() -> ReconciliationEvidence:
    account = PortfolioAccount(
        "stage8-account",
        ACCOUNT_CURRENCY,
        Money(Decimal("10000"), ACCOUNT_CURRENCY),
        TimestampNs(0),
        CONFIG_HASH,
    )
    ledger = PortfolioLedger(account)
    identity = InstrumentIdentity(
        INSTRUMENT,
        VENUE,
        "BTCUSDT",
        BASE_CURRENCY,
        ACCOUNT_CURRENCY,
        "BTCUSDT",
    )
    fill = Fill(
        FILL_ID,
        ORDER_ID,
        INSTRUMENT,
        OrderSide.BUY,
        Quantity(Decimal("1")),
        Price(Decimal("100")),
        Decimal("1"),
        ACCOUNT_CURRENCY,
        TimestampNs(100),
    )
    ledger.apply_fill(fill, identity, source_reference="stage8.3-test-fill")
    snapshot = build_snapshot(
        account,
        ledger.state,
        TimestampNs(200),
        {INSTRUMENT: ValuationMark(Price(Decimal("110")), TimestampNs(200), "stage8.3-mark")},
        dataset_revision_references=("stage8-dataset:stage8-revision-1",),
    )
    intent = OrderIntent(
        ORDER_ID,
        INSTRUMENT,
        OrderSide.BUY,
        OrderType.MARKET,
        Quantity(Decimal("1")),
        TimestampNs(0),
        STRATEGY,
        RunId("stage8-run"),
        account_id=account.account_id,
        proposal_id=PROPOSAL_ID,
        venue_id=VENUE,
        eligible_execution_timestamp_ns=TimestampNs(100),
        dataset_revision_id=DATASET_REVISION,
        idempotency_key="c" * 64,
    )
    order = OrderRecord(
        intent,
        "stage8-client-order",
        None,
        OrderState.FILLED,
        Quantity(Decimal("1")),
        Quantity(Decimal("1")),
        Quantity(Decimal("0")),
        TimestampNs(50),
        TimestampNs(100),
        (str(FILL_ID),),
        Price(Decimal("100")),
    )
    transitions = (
        OrderTransition(
            str(ORDER_ID),
            None,
            LifecycleEvent.CREATED,
            OrderState.NEW_PENDING,
            "stage8-event-created",
            TimestampNs(50),
            Decimal(0),
            Decimal(0),
            Decimal(0),
            Decimal(0),
            "order created",
        ),
        OrderTransition(
            str(ORDER_ID),
            OrderState.NEW_PENDING,
            LifecycleEvent.VALIDATED,
            OrderState.ACKED,
            "stage8-event-acked",
            TimestampNs(60),
            Decimal(0),
            Decimal(0),
            Decimal(0),
            Decimal("1"),
            "order accepted",
        ),
        OrderTransition(
            str(ORDER_ID),
            OrderState.ACKED,
            LifecycleEvent.FULL_FILL,
            OrderState.FILLED,
            "stage8-event-filled",
            TimestampNs(100),
            Decimal(0),
            Decimal("1"),
            Decimal("1"),
            Decimal(0),
            "order fully filled",
        ),
    )
    return ReconciliationEvidence(
        account=account,
        ledger_state=ledger.state,
        journal=LedgerJournalSnapshot(1, ledger.journal.transactions),
        account_snapshot=snapshot,
        oms_orders=(order,),
        oms_fills=(fill,),
        oms_transitions=transitions,
        oms_initial_positions=(),
        oms_initial_applied_fill_ids=(),
    )


def test_accounting_invariant_registry_is_unique_immutable_and_versioned() -> None:
    registry = AccountingInvariantRegistry()
    ids = tuple(item.invariant_id for item in registry.definitions)
    assert len(ids) == len(set(ids))
    assert registry.VERSION == "stage-8.3-accounting-invariants-v1"
    assert AccountingInvariantId.NAV_CASH_INVENTORY in ids
    assert AccountingInvariantId.JOURNAL_HASH_CHAIN in ids
    assert AccountingInvariantId.OMS_TRANSITION_CHAIN in ids

    definition = registry.definitions[0]
    with pytest.raises(ValueError, match="must be unique"):
        AccountingInvariantRegistry((definition, definition))
    with pytest.raises(ValueError, match="finite and nonnegative"):
        InvariantDefinition(
            definition.invariant_id,
            "ledger",
            "x = y",
            "_cash_journal",
            Decimal("-1"),
            InvariantSeverity.CRITICAL,
        )


def test_accounting_and_oms_invariants_reconcile_independent_ledger_evidence() -> None:
    evidence = make_accounting_evidence()
    report = CrossStageReconciliationEngine().reconcile(evidence)
    by_id = {item.invariant_id: item for item in report.results}

    for invariant_id in (
        AccountingInvariantId.CASH_JOURNAL,
        AccountingInvariantId.INVENTORY_JOURNAL,
        AccountingInvariantId.COST_BASIS_JOURNAL,
        AccountingInvariantId.FEES_JOURNAL,
        AccountingInvariantId.REALIZED_PNL_JOURNAL,
        AccountingInvariantId.JOURNAL_HASH_CHAIN,
        AccountingInvariantId.FILL_CASH_FLOW,
        AccountingInvariantId.NAV_CASH_INVENTORY,
        AccountingInvariantId.POSITION_VALUATION,
        AccountingInvariantId.SNAPSHOT_LEDGER,
        AccountingInvariantId.OMS_FILL_LEDGER,
        AccountingInvariantId.OMS_ORDER_QUANTITY,
        AccountingInvariantId.OMS_INVENTORY,
        AccountingInvariantId.OMS_TRANSITION_CHAIN,
    ):
        assert by_id[invariant_id].status is InvariantStatus.PASS

    assert report.status is InvariantStatus.INDETERMINATE
    assert (
        by_id[AccountingInvariantId.STAGE7_STAGE6_EXECUTION_LINK].status
        is InvariantStatus.INDETERMINATE
    )
    assert (
        by_id[AccountingInvariantId.TARGET_ACTUAL_HOLDINGS].status
        is InvariantStatus.INDETERMINATE
    )
    assert report.report_id == CrossStageReconciliationEngine().reconcile(evidence).report_id


def test_nav_and_journal_tampering_are_detected_without_mutating_evidence() -> None:
    evidence = make_accounting_evidence()
    bad_snapshot = replace(
        evidence.account_snapshot,
        nav=Money(Decimal("10010"), ACCOUNT_CURRENCY),
    )
    bad_transaction = replace(
        evidence.journal.transactions[-1],
        cash_delta=Decimal("-102"),
    )
    bad_journal = LedgerJournalSnapshot(
        evidence.journal.schema_version,
        evidence.journal.transactions[:-1] + (bad_transaction,),
    )
    report = CrossStageReconciliationEngine().reconcile(
        replace(evidence, account_snapshot=bad_snapshot, journal=bad_journal)
    )
    by_id = {item.invariant_id: item for item in report.results}
    assert by_id[AccountingInvariantId.NAV_CASH_INVENTORY].status is InvariantStatus.FAIL
    assert by_id[AccountingInvariantId.CASH_JOURNAL].status is InvariantStatus.FAIL
    assert by_id[AccountingInvariantId.JOURNAL_HASH_CHAIN].status is InvariantStatus.FAIL
    assert evidence.account_snapshot.nav.amount == Decimal("10009")


def test_oms_duplicate_missing_and_mismatched_fill_evidence_fails_closed() -> None:
    evidence = make_accounting_evidence()
    engine = CrossStageReconciliationEngine()

    duplicate = engine.reconcile(
        replace(evidence, oms_fills=(evidence.oms_fills[0], evidence.oms_fills[0]))
    )
    duplicate_results = {item.invariant_id: item for item in duplicate.results}
    assert duplicate_results[AccountingInvariantId.OMS_FILL_LEDGER].status is InvariantStatus.FAIL
    assert (
        duplicate_results[AccountingInvariantId.OMS_ORDER_QUANTITY].status
        is InvariantStatus.FAIL
    )
    assert duplicate_results[AccountingInvariantId.OMS_INVENTORY].status is InvariantStatus.FAIL

    missing = engine.reconcile(replace(evidence, oms_fills=()))
    missing_results = {item.invariant_id: item for item in missing.results}
    assert missing_results[AccountingInvariantId.OMS_FILL_LEDGER].status is InvariantStatus.FAIL
    assert missing_results[AccountingInvariantId.FILL_CASH_FLOW].status is InvariantStatus.FAIL

    mismatched_intent = replace(
        evidence.oms_orders[0].intent,
        requested_quantity=Quantity(Decimal("2")),
    )
    mismatched_order = replace(
        evidence.oms_orders[0],
        intent=mismatched_intent,
        accepted_quantity=Quantity(Decimal("2")),
        cumulative_filled_quantity=Quantity(Decimal("2")),
        leaves_quantity=Quantity(Decimal("0")),
    )
    mismatch = engine.reconcile(replace(evidence, oms_orders=(mismatched_order,)))
    mismatch_results = {item.invariant_id: item for item in mismatch.results}
    assert mismatch_results[AccountingInvariantId.OMS_ORDER_QUANTITY].status is InvariantStatus.FAIL


def make_lineage_evidence(
    *, risk_decision: RiskDecision = RiskDecision.APPROVED
) -> ReconciliationEvidence:
    decision_id = "d" * 64
    feature_id = "e" * 64
    snapshot_id = "f" * 64
    optimization_id = "1" * 64
    validation_id = "2" * 64
    decision = SimpleNamespace(
        decision_id=decision_id,
        instrument_id=INSTRUMENT,
        feature_result_id=feature_id,
        decision_ts_ns=TimestampNs(10),
    )
    eligibility = SimpleNamespace(
        instrument_id=INSTRUMENT,
        valid=True,
        source_decision_id=decision_id,
        source_feature_result_id=feature_id,
    )
    problem = SimpleNamespace(
        input_snapshot_id=snapshot_id,
        decision_timestamp=TimestampNs(10),
        portfolio_state=SimpleNamespace(portfolio_id="portfolio-1"),
        eligibility=(eligibility,),
    )
    result = SimpleNamespace(
        optimization_id=optimization_id,
        input_snapshot_id=snapshot_id,
        decision_timestamp=TimestampNs(10),
        portfolio_id="portfolio-1",
        target_weights=(SimpleNamespace(instrument_id=INSTRUMENT),),
    )
    risk = SimpleNamespace(
        validation_id=validation_id,
        optimization_id=optimization_id,
        input_snapshot_id=snapshot_id,
        decision_timestamp=TimestampNs(10),
        portfolio_id="portfolio-1",
        decision=risk_decision,
    )
    proposal = SimpleNamespace(
        proposal_id=PROPOSAL_ID,
        decision_ts_ns=TimestampNs(10),
        eligible_execution_ts_ns=TimestampNs(20),
        dataset_revision_id=DATASET_REVISION,
        weights=((INSTRUMENT, PortfolioWeight(Decimal("1"))),),
    )
    intent = SimpleNamespace(
        proposal_id=PROPOSAL_ID,
        decision_ts_ns=TimestampNs(10),
        eligible_execution_timestamp_ns=TimestampNs(20),
        dataset_revision_id=DATASET_REVISION,
    )
    plan = SimpleNamespace(
        proposal_id=PROPOSAL_ID,
        decision_ts_ns=TimestampNs(10),
        eligible_execution_ts_ns=TimestampNs(20),
        dataset_revision_id=str(DATASET_REVISION),
        sell_intents=(),
        buy_intents=(intent,),
    )
    return ReconciliationEvidence(
        strategy_decisions=(decision,),
        optimization_problem=problem,
        optimization_result=result,
        risk_validation_report=risk,
        target_proposal=proposal,
        rebalance_plan=plan,
    )


def test_stage5_stage7_and_stage5_stage6_links_reconcile_but_stage7_execution_is_unlinked(
) -> None:
    report = CrossStageReconciliationEngine().reconcile(make_lineage_evidence())
    by_id = {item.invariant_id: item for item in report.results}
    assert (
        by_id[AccountingInvariantId.STAGE5_STAGE7_DECISION_LINEAGE].status
        is InvariantStatus.PASS
    )
    assert by_id[AccountingInvariantId.STAGE7_PROBLEM_RESULT_LINEAGE].status is InvariantStatus.PASS
    assert (
        by_id[AccountingInvariantId.STAGE7_RISK_VALIDATION_LINEAGE].status
        is InvariantStatus.PASS
    )
    assert (
        by_id[AccountingInvariantId.STAGE5_STAGE6_PROPOSAL_PLAN_LINEAGE].status
        is InvariantStatus.PASS
    )
    assert (
        by_id[AccountingInvariantId.STAGE7_STAGE6_EXECUTION_LINK].status
        is InvariantStatus.INDETERMINATE
    )


def test_lineage_mismatches_and_rejected_risk_execution_are_failures() -> None:
    evidence = make_lineage_evidence()
    bad_problem = SimpleNamespace(
        input_snapshot_id="9" * 64,
        decision_timestamp=evidence.optimization_problem.decision_timestamp,
        portfolio_state=evidence.optimization_problem.portfolio_state,
        eligibility=evidence.optimization_problem.eligibility,
    )
    bad_result = SimpleNamespace(
        optimization_id=evidence.optimization_result.optimization_id,
        input_snapshot_id="8" * 64,
        decision_timestamp=evidence.optimization_result.decision_timestamp,
        portfolio_id=evidence.optimization_result.portfolio_id,
        target_weights=evidence.optimization_result.target_weights,
    )
    bad_risk = SimpleNamespace(
        validation_id=evidence.risk_validation_report.validation_id,
        optimization_id="7" * 64,
        input_snapshot_id=evidence.risk_validation_report.input_snapshot_id,
        decision_timestamp=evidence.risk_validation_report.decision_timestamp,
        portfolio_id=evidence.risk_validation_report.portfolio_id,
        decision=evidence.risk_validation_report.decision,
    )
    bad_plan = SimpleNamespace(
        proposal_id="6" * 64,
        decision_ts_ns=evidence.rebalance_plan.decision_ts_ns,
        eligible_execution_ts_ns=evidence.rebalance_plan.eligible_execution_ts_ns,
        dataset_revision_id=evidence.rebalance_plan.dataset_revision_id,
        sell_intents=evidence.rebalance_plan.sell_intents,
        buy_intents=evidence.rebalance_plan.buy_intents,
    )
    engine = CrossStageReconciliationEngine()
    report = engine.reconcile(
        replace(
            evidence,
            optimization_problem=bad_problem,
            optimization_result=bad_result,
            risk_validation_report=bad_risk,
            rebalance_plan=bad_plan,
        )
    )
    by_id = {item.invariant_id: item for item in report.results}
    assert by_id[AccountingInvariantId.STAGE7_PROBLEM_RESULT_LINEAGE].status is InvariantStatus.FAIL
    assert (
        by_id[AccountingInvariantId.STAGE7_RISK_VALIDATION_LINEAGE].status
        is InvariantStatus.FAIL
    )
    assert (
        by_id[AccountingInvariantId.STAGE5_STAGE6_PROPOSAL_PLAN_LINEAGE].status
        is InvariantStatus.FAIL
    )

    rejected = engine.reconcile(make_lineage_evidence(risk_decision=RiskDecision.REJECTED))
    rejected_results = {item.invariant_id: item for item in rejected.results}
    assert (
        rejected_results[AccountingInvariantId.STAGE7_STAGE6_EXECUTION_LINK].status
        is InvariantStatus.FAIL
    )


def test_missing_accounting_evidence_is_indeterminate_not_zero_or_pass() -> None:
    report = CrossStageReconciliationEngine().reconcile(ReconciliationEvidence())
    assert report.status is InvariantStatus.INDETERMINATE
    assert all(item.status is InvariantStatus.INDETERMINATE for item in report.results)


def test_target_actual_weight_difference_is_reported_not_mislabeled_as_accounting_failure() -> None:
    evidence = make_accounting_evidence()
    proposal = SimpleNamespace(
        proposal_id=PROPOSAL_ID,
        decision_ts_ns=TimestampNs(10),
        eligible_execution_ts_ns=TimestampNs(20),
        dataset_revision_id=DATASET_REVISION,
        weights=((INSTRUMENT, PortfolioWeight(Decimal("0.5"))),),
    )
    report = CrossStageReconciliationEngine().reconcile(
        ReconciliationEvidence(target_proposal=proposal, account_snapshot=evidence.account_snapshot)
    )
    result = next(
        item for item in report.results
        if item.invariant_id is AccountingInvariantId.TARGET_ACTUAL_HOLDINGS
    )
    assert result.status is InvariantStatus.INDETERMINATE
    assert result.residual is not None and result.residual > 0
    assert "fills may be partial" in result.diagnostic


def test_registry_and_report_validation_reject_inconsistent_or_unverifiable_definitions() -> None:
    definition = AccountingInvariantRegistry().definitions[0]
    with pytest.raises(ValueError, match="must be nonempty"):
        InvariantDefinition(
            definition.invariant_id,
            "",
            definition.formula,
            definition.validator_key,
            Decimal(0),
            InvariantSeverity.CRITICAL,
        )
    with pytest.raises(ValueError, match="requires a diagnostic"):
        InvariantResult(
            definition.invariant_id,
            InvariantStatus.PASS,
            InvariantSeverity.CRITICAL,
            "0",
            "0",
            Decimal(0),
            Decimal(0),
            "",
        )
    with pytest.raises(ValueError, match="report ID"):
        ReconciliationReport(
            "invalid",
            AccountingInvariantRegistry.VERSION,
            InvariantStatus.INDETERMINATE,
            (),
        )

    custom = InvariantDefinition(
        AccountingInvariantId.CASH_JOURNAL,
        "test",
        "cash = cash",
        "_missing_validator",
        Decimal(0),
        InvariantSeverity.MEDIUM,
    )
    unknown = CrossStageReconciliationEngine(
        AccountingInvariantRegistry((custom,))
    ).reconcile(ReconciliationEvidence())
    assert unknown.status is InvariantStatus.INDETERMINATE
    assert "no validator" in unknown.results[0].diagnostic


def test_oms_transition_chain_rejects_unknown_duplicate_missing_and_discontinuous_events() -> None:
    evidence = make_accounting_evidence()
    engine = CrossStageReconciliationEngine()
    first, second, third = evidence.oms_transitions

    cases = (
        (replace(first, order_id="unknown-order"),),
        (first, first),
        (replace(first, previous_state=OrderState.ACKED), second, third),
        (first, third, second),
    )
    for transitions in cases:
        report = engine.reconcile(replace(evidence, oms_transitions=transitions))
        result = next(
            item for item in report.results
            if item.invariant_id is AccountingInvariantId.OMS_TRANSITION_CHAIN
        )
        assert result.status is InvariantStatus.FAIL


def test_fill_referencing_unknown_order_is_not_silently_reconciled() -> None:
    evidence = make_accounting_evidence()
    unknown_order_fill = replace(
        evidence.oms_fills[0],
        order_id=OrderId("unknown-order"),
    )
    report = CrossStageReconciliationEngine().reconcile(
        replace(evidence, oms_fills=(unknown_order_fill,))
    )
    by_id = {item.invariant_id: item for item in report.results}
    assert by_id[AccountingInvariantId.OMS_ORDER_QUANTITY].status is InvariantStatus.FAIL
    assert by_id[AccountingInvariantId.OMS_FILL_LEDGER].status is InvariantStatus.FAIL


def test_stage5_to_stage7_lineage_rejects_missing_unresolved_and_mismatched_decisions() -> None:
    evidence = make_lineage_evidence()
    original = evidence.optimization_problem
    engine = CrossStageReconciliationEngine()
    variants = (
        SimpleNamespace(
            input_snapshot_id=original.input_snapshot_id,
            decision_timestamp=original.decision_timestamp,
            portfolio_state=original.portfolio_state,
            eligibility=(
                SimpleNamespace(
                    instrument_id=INSTRUMENT,
                    valid=True,
                    source_decision_id=None,
                    source_feature_result_id="e" * 64,
                ),
            ),
        ),
        SimpleNamespace(
            input_snapshot_id=original.input_snapshot_id,
            decision_timestamp=original.decision_timestamp,
            portfolio_state=original.portfolio_state,
            eligibility=(
                SimpleNamespace(
                    instrument_id=INSTRUMENT,
                    valid=True,
                    source_decision_id="9" * 64,
                    source_feature_result_id="e" * 64,
                ),
            ),
        ),
        SimpleNamespace(
            input_snapshot_id=original.input_snapshot_id,
            decision_timestamp=original.decision_timestamp,
            portfolio_state=original.portfolio_state,
            eligibility=(
                SimpleNamespace(
                    instrument_id=INSTRUMENT,
                    valid=True,
                    source_decision_id="d" * 64,
                    source_feature_result_id="9" * 64,
                ),
            ),
        ),
    )
    for problem in variants:
        report = engine.reconcile(
            replace(evidence, optimization_problem=problem)
        )
        result = next(
            item for item in report.results
            if item.invariant_id is AccountingInvariantId.STAGE5_STAGE7_DECISION_LINEAGE
        )
        assert result.status is InvariantStatus.FAIL


def test_explicit_optimizer_and_risk_ids_allow_stage7_to_stage6_link_pass() -> None:
    evidence = make_lineage_evidence()
    plan = SimpleNamespace(
        proposal_id=evidence.rebalance_plan.proposal_id,
        decision_ts_ns=evidence.rebalance_plan.decision_ts_ns,
        eligible_execution_ts_ns=evidence.rebalance_plan.eligible_execution_ts_ns,
        dataset_revision_id=evidence.rebalance_plan.dataset_revision_id,
        sell_intents=evidence.rebalance_plan.sell_intents,
        buy_intents=evidence.rebalance_plan.buy_intents,
        optimization_id=evidence.optimization_result.optimization_id,
        risk_validation_id=evidence.risk_validation_report.validation_id,
    )
    report = CrossStageReconciliationEngine().reconcile(
        replace(evidence, rebalance_plan=plan)
    )
    result = next(
        item for item in report.results
        if item.invariant_id is AccountingInvariantId.STAGE7_STAGE6_EXECUTION_LINK
    )
    assert result.status is InvariantStatus.PASS


def test_journal_sequence_tampering_is_detected() -> None:
    evidence = make_accounting_evidence()
    last = replace(
        evidence.journal.transactions[-1],
        ledger_sequence=3,
        previous_record_hash="0" * 64,
    )
    journal = LedgerJournalSnapshot(
        evidence.journal.schema_version,
        evidence.journal.transactions[:-1] + (last,),
    )
    report = CrossStageReconciliationEngine().reconcile(
        replace(evidence, journal=journal)
    )
    result = next(
        item for item in report.results
        if item.invariant_id is AccountingInvariantId.JOURNAL_HASH_CHAIN
    )
    assert result.status is InvariantStatus.FAIL


def test_accounting_invariants_detect_inventory_cost_fee_pnl_and_snapshot_mismatches() -> None:
    evidence = make_accounting_evidence()
    engine = CrossStageReconciliationEngine()
    state = evidence.ledger_state
    position = state.positions[0]

    variants = (
        (
            replace(
                evidence,
                ledger_state=replace(
                    state,
                    positions=(replace(position, quantity=Decimal("2")),),
                ),
            ),
            AccountingInvariantId.INVENTORY_JOURNAL,
        ),
        (
            replace(
                evidence,
                ledger_state=replace(
                    state,
                    positions=(replace(position, cost_basis=Decimal("102")),),
                ),
            ),
            AccountingInvariantId.COST_BASIS_JOURNAL,
        ),
        (
            replace(evidence, ledger_state=replace(state, total_fees=Decimal("2"))),
            AccountingInvariantId.FEES_JOURNAL,
        ),
        (
            replace(evidence, ledger_state=replace(state, realized_pnl=Decimal("1"))),
            AccountingInvariantId.REALIZED_PNL_JOURNAL,
        ),
        (
            replace(
                evidence,
                account_snapshot=replace(
                    evidence.account_snapshot,
                    inventory_value=Decimal("111"),
                ),
            ),
            AccountingInvariantId.POSITION_VALUATION,
        ),
        (
            replace(
                evidence,
                account_snapshot=replace(
                    evidence.account_snapshot,
                    account_id="tampered-account",
                ),
            ),
            AccountingInvariantId.SNAPSHOT_LEDGER,
        ),
    )
    for variant, invariant_id in variants:
        report = engine.reconcile(variant)
        result = next(item for item in report.results if item.invariant_id is invariant_id)
        assert result.status is InvariantStatus.FAIL


def test_fill_cash_flow_rejects_fee_or_notional_mismatch() -> None:
    evidence = make_accounting_evidence()
    bad_fill = replace(evidence.oms_fills[0], fee=Decimal("2"))
    report = CrossStageReconciliationEngine().reconcile(
        replace(evidence, oms_fills=(bad_fill,))
    )
    result = next(
        item for item in report.results
        if item.invariant_id is AccountingInvariantId.FILL_CASH_FLOW
    )
    assert result.status is InvariantStatus.FAIL


def test_stage7_execution_link_rejects_mismatched_explicit_ids() -> None:
    evidence = make_lineage_evidence()
    plan = SimpleNamespace(
        proposal_id=evidence.rebalance_plan.proposal_id,
        decision_ts_ns=evidence.rebalance_plan.decision_ts_ns,
        eligible_execution_ts_ns=evidence.rebalance_plan.eligible_execution_ts_ns,
        dataset_revision_id=evidence.rebalance_plan.dataset_revision_id,
        sell_intents=evidence.rebalance_plan.sell_intents,
        buy_intents=evidence.rebalance_plan.buy_intents,
        optimization_id="9" * 64,
        risk_validation_id=evidence.risk_validation_report.validation_id,
    )
    report = CrossStageReconciliationEngine().reconcile(
        replace(evidence, rebalance_plan=plan)
    )
    result = next(
        item for item in report.results
        if item.invariant_id is AccountingInvariantId.STAGE7_STAGE6_EXECUTION_LINK
    )
    assert result.status is InvariantStatus.FAIL


def test_target_actual_holdings_is_indeterminate_when_nav_is_nonpositive() -> None:
    evidence = make_accounting_evidence()
    proposal = SimpleNamespace(
        proposal_id=PROPOSAL_ID,
        decision_ts_ns=TimestampNs(10),
        eligible_execution_ts_ns=TimestampNs(20),
        dataset_revision_id=DATASET_REVISION,
        weights=((INSTRUMENT, PortfolioWeight(Decimal("1"))),),
    )
    snapshot = replace(
        evidence.account_snapshot,
        nav=Money(Decimal("0"), ACCOUNT_CURRENCY),
    )
    report = CrossStageReconciliationEngine().reconcile(
        ReconciliationEvidence(target_proposal=proposal, account_snapshot=snapshot)
    )
    result = next(
        item for item in report.results
        if item.invariant_id is AccountingInvariantId.TARGET_ACTUAL_HOLDINGS
    )
    assert result.status is InvariantStatus.INDETERMINATE
    assert "nonpositive NAV" in result.diagnostic


def test_invariant_result_and_reconciliation_report_reject_invalid_values() -> None:
    definition = AccountingInvariantRegistry().definitions[0]
    with pytest.raises(ValueError, match="tolerance"):
        InvariantResult(
            definition.invariant_id,
            InvariantStatus.PASS,
            InvariantSeverity.CRITICAL,
            "0",
            "0",
            Decimal(0),
            Decimal("-1"),
            "invalid tolerance",
        )
    with pytest.raises(ValueError, match="residual"):
        InvariantResult(
            definition.invariant_id,
            InvariantStatus.FAIL,
            InvariantSeverity.CRITICAL,
            "0",
            "1",
            Decimal("NaN"),
            Decimal(0),
            "invalid residual",
        )

    report = CrossStageReconciliationEngine().reconcile(ReconciliationEvidence())
    with pytest.raises(ValueError, match="unique and canonically ordered"):
        ReconciliationReport(
            "a" * 64,
            report.registry_version,
            report.status,
            report.results + (report.results[0],),
        )
    with pytest.raises(ValueError, match="does not match"):
        ReconciliationReport(
            "a" * 64,
            report.registry_version,
            InvariantStatus.PASS,
            report.results,
        )


def test_missing_transition_history_and_missing_fill_journal_entry_are_detected() -> None:
    evidence = make_accounting_evidence()
    engine = CrossStageReconciliationEngine()

    missing_transitions = engine.reconcile(
        replace(evidence, oms_transitions=())
    )
    transition_result = next(
        item for item in missing_transitions.results
        if item.invariant_id is AccountingInvariantId.OMS_TRANSITION_CHAIN
    )
    assert transition_result.status is InvariantStatus.FAIL

    journal_without_fill = LedgerJournalSnapshot(
        evidence.journal.schema_version,
        evidence.journal.transactions[:-1],
    )
    missing_cash_entry = engine.reconcile(
        replace(evidence, journal=journal_without_fill)
    )
    cash_result = next(
        item for item in missing_cash_entry.results
        if item.invariant_id is AccountingInvariantId.FILL_CASH_FLOW
    )
    assert cash_result.status is InvariantStatus.FAIL
