"""Read-only cross-stage accounting and lineage reconciliation."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from hashlib import sha256

from momentum_research_lab.domain.orders import Fill
from momentum_research_lab.execution.oms.models import OrderRecord, OrderTransition
from momentum_research_lab.execution.rebalance import RebalancePlan
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.optimization.problem import OptimizationProblem
from momentum_research_lab.optimization.results import OptimizationResult
from momentum_research_lab.optimization.validation import RiskDecision, RiskValidationReport
from momentum_research_lab.portfolio.account import PortfolioAccount
from momentum_research_lab.portfolio.journal import LedgerJournalSnapshot
from momentum_research_lab.portfolio.ledger import LedgerState
from momentum_research_lab.portfolio.positions import PositionState
from momentum_research_lab.portfolio.snapshots import AccountSnapshot
from momentum_research_lab.strategies.multi_instrument import TargetPortfolioProposal
from momentum_research_lab.strategies.results import StrategyDecision


class InvariantStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    INDETERMINATE = "INDETERMINATE"


class InvariantSeverity(StrEnum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"


class AccountingInvariantId(StrEnum):
    CASH_JOURNAL = "CASH_JOURNAL"
    INVENTORY_JOURNAL = "INVENTORY_JOURNAL"
    COST_BASIS_JOURNAL = "COST_BASIS_JOURNAL"
    FEES_JOURNAL = "FEES_JOURNAL"
    REALIZED_PNL_JOURNAL = "REALIZED_PNL_JOURNAL"
    JOURNAL_HASH_CHAIN = "JOURNAL_HASH_CHAIN"
    FILL_CASH_FLOW = "FILL_CASH_FLOW"
    NAV_CASH_INVENTORY = "NAV_CASH_INVENTORY"
    POSITION_VALUATION = "POSITION_VALUATION"
    SNAPSHOT_LEDGER = "SNAPSHOT_LEDGER"
    OMS_FILL_LEDGER = "OMS_FILL_LEDGER"
    OMS_ORDER_QUANTITY = "OMS_ORDER_QUANTITY"
    OMS_INVENTORY = "OMS_INVENTORY"
    OMS_TRANSITION_CHAIN = "OMS_TRANSITION_CHAIN"
    STAGE5_STAGE7_DECISION_LINEAGE = "STAGE5_STAGE7_DECISION_LINEAGE"
    STAGE7_PROBLEM_RESULT_LINEAGE = "STAGE7_PROBLEM_RESULT_LINEAGE"
    STAGE7_RISK_VALIDATION_LINEAGE = "STAGE7_RISK_VALIDATION_LINEAGE"
    STAGE5_STAGE6_PROPOSAL_PLAN_LINEAGE = "STAGE5_STAGE6_PROPOSAL_PLAN_LINEAGE"
    STAGE7_STAGE6_EXECUTION_LINK = "STAGE7_STAGE6_EXECUTION_LINK"
    TARGET_ACTUAL_HOLDINGS = "TARGET_ACTUAL_HOLDINGS"


@dataclass(frozen=True, slots=True)
class InvariantDefinition:
    invariant_id: AccountingInvariantId
    subsystem: str
    formula: str
    validator_key: str
    tolerance: Decimal
    severity: InvariantSeverity

    def __post_init__(self) -> None:
        if not self.subsystem.strip() or not self.formula.strip() or not self.validator_key.strip():
            raise ValueError("invariant subsystem, formula and validator must be nonempty")
        if not self.tolerance.is_finite() or self.tolerance < 0:
            raise ValueError("invariant tolerance must be finite and nonnegative")


@dataclass(frozen=True, slots=True)
class InvariantResult:
    invariant_id: AccountingInvariantId
    status: InvariantStatus
    severity: InvariantSeverity
    expected: str | None
    actual: str | None
    residual: Decimal | None
    tolerance: Decimal
    diagnostic: str

    def __post_init__(self) -> None:
        if not self.diagnostic.strip():
            raise ValueError("invariant result requires a diagnostic")
        if not self.tolerance.is_finite() or self.tolerance < 0:
            raise ValueError("invariant result tolerance must be finite and nonnegative")
        if self.residual is not None and not self.residual.is_finite():
            raise ValueError("invariant residual must be finite")


@dataclass(frozen=True, slots=True)
class ReconciliationEvidence:
    account: PortfolioAccount | None = None
    ledger_state: LedgerState | None = None
    journal: LedgerJournalSnapshot | None = None
    account_snapshot: AccountSnapshot | None = None
    oms_orders: tuple[OrderRecord, ...] | None = None
    oms_fills: tuple[Fill, ...] | None = None
    oms_transitions: tuple[OrderTransition, ...] | None = None
    oms_initial_positions: tuple[PositionState, ...] | None = None
    oms_initial_applied_fill_ids: tuple[str, ...] | None = None
    strategy_decisions: tuple[StrategyDecision, ...] | None = None
    optimization_problem: OptimizationProblem | None = None
    optimization_result: OptimizationResult | None = None
    risk_validation_report: RiskValidationReport | None = None
    target_proposal: TargetPortfolioProposal | None = None
    rebalance_plan: RebalancePlan | None = None


@dataclass(frozen=True, slots=True)
class ReconciliationReport:
    report_id: str
    registry_version: str
    status: InvariantStatus
    results: tuple[InvariantResult, ...]

    def __post_init__(self) -> None:
        if len(self.report_id) != 64 or any(
            char not in "0123456789abcdef" for char in self.report_id
        ):
            raise ValueError("reconciliation report ID must be lowercase SHA-256")
        ids = tuple(item.invariant_id for item in self.results)
        if ids != tuple(sorted(set(ids), key=str)):
            raise ValueError("reconciliation results must be unique and canonically ordered")
        expected_status = (
            InvariantStatus.FAIL
            if any(item.status is InvariantStatus.FAIL for item in self.results)
            else InvariantStatus.INDETERMINATE
            if any(item.status is InvariantStatus.INDETERMINATE for item in self.results)
            else InvariantStatus.PASS
        )
        if self.status is not expected_status:
            raise ValueError("reconciliation report status does not match invariant results")


class AccountingInvariantRegistry:
    """Versioned immutable catalogue of mathematical and logical accounting checks."""

    VERSION = "stage-8.3-accounting-invariants-v1"

    def __init__(self, definitions: tuple[InvariantDefinition, ...] | None = None) -> None:
        source = definitions or self.default_definitions()
        ordered = tuple(sorted(source, key=lambda item: item.invariant_id.value))
        ids = tuple(item.invariant_id for item in ordered)
        if len(ids) != len(set(ids)):
            raise ValueError("accounting invariant IDs must be unique")
        self._definitions = ordered

    @property
    def definitions(self) -> tuple[InvariantDefinition, ...]:
        return self._definitions

    @staticmethod
    def default_definitions() -> tuple[InvariantDefinition, ...]:
        zero = Decimal(0)
        critical = InvariantSeverity.CRITICAL
        high = InvariantSeverity.HIGH
        medium = InvariantSeverity.MEDIUM

        def define(
            invariant_id: AccountingInvariantId,
            subsystem: str,
            formula: str,
            validator: str,
            severity: InvariantSeverity,
        ) -> InvariantDefinition:
            return InvariantDefinition(
                invariant_id, subsystem, formula, validator, zero, severity
            )

        return (
            define(
                AccountingInvariantId.CASH_JOURNAL,
                "ledger",
                "sum(journal.cash_delta) = ledger.cash.total",
                "_cash_journal",
                critical,
            ),
            define(
                AccountingInvariantId.INVENTORY_JOURNAL,
                "ledger",
                "per-instrument journal quantity = ledger position quantity",
                "_inventory_journal",
                critical,
            ),
            define(
                AccountingInvariantId.COST_BASIS_JOURNAL,
                "ledger",
                "per-instrument journal cost basis = ledger position cost basis",
                "_cost_basis_journal",
                critical,
            ),
            define(
                AccountingInvariantId.FEES_JOURNAL,
                "ledger",
                "sum(journal.fee_amount) = ledger.total_fees",
                "_fees_journal",
                critical,
            ),
            define(
                AccountingInvariantId.REALIZED_PNL_JOURNAL,
                "ledger",
                "sum(journal.realized_pnl_delta) = ledger.realized_pnl",
                "_realized_pnl_journal",
                critical,
            ),
            define(
                AccountingInvariantId.JOURNAL_HASH_CHAIN,
                "journal",
                "journal sequence and record hashes are contiguous and valid",
                "_journal_hash_chain",
                critical,
            ),
            define(
                AccountingInvariantId.FILL_CASH_FLOW,
                "ledger",
                "per-fill cash delta = signed notional less fee",
                "_fill_cash_flow",
                critical,
            ),
            define(
                AccountingInvariantId.NAV_CASH_INVENTORY,
                "valuation",
                "NAV = cash.total + marked inventory value",
                "_nav_cash_inventory",
                critical,
            ),
            define(
                AccountingInvariantId.POSITION_VALUATION,
                "valuation",
                "snapshot inventory value = sum(position market value)",
                "_position_valuation",
                high,
            ),
            define(
                AccountingInvariantId.SNAPSHOT_LEDGER,
                "portfolio",
                "snapshot accounting fields = authoritative ledger state",
                "_snapshot_ledger",
                critical,
            ),
            define(
                AccountingInvariantId.OMS_FILL_LEDGER,
                "oms",
                "each OMS fill appears once in ledger with identical digest",
                "_oms_fill_ledger",
                critical,
            ),
            define(
                AccountingInvariantId.OMS_ORDER_QUANTITY,
                "oms",
                "sum(fill quantity by order) = cumulative filled quantity",
                "_oms_order_quantity",
                critical,
            ),
            define(
                AccountingInvariantId.OMS_INVENTORY,
                "oms",
                "initial inventory plus signed fills = ledger inventory",
                "_oms_inventory",
                critical,
            ),
            define(
                AccountingInvariantId.OMS_TRANSITION_CHAIN,
                "oms",
                "order transitions are continuous, ordered and idempotent",
                "_oms_transition_chain",
                high,
            ),
            define(
                AccountingInvariantId.STAGE5_STAGE7_DECISION_LINEAGE,
                "strategy-optimization",
                "Stage 7 eligibility IDs resolve to Stage 5 decisions",
                "_stage5_stage7_decision_lineage",
                high,
            ),
            define(
                AccountingInvariantId.STAGE7_PROBLEM_RESULT_LINEAGE,
                "optimization",
                "result references the exact immutable problem snapshot",
                "_stage7_problem_result_lineage",
                high,
            ),
            define(
                AccountingInvariantId.STAGE7_RISK_VALIDATION_LINEAGE,
                "risk",
                "risk report references the exact optimizer result",
                "_stage7_risk_validation_lineage",
                high,
            ),
            define(
                AccountingInvariantId.STAGE5_STAGE6_PROPOSAL_PLAN_LINEAGE,
                "execution-planning",
                "rebalance plan references the exact Stage 5 proposal",
                "_stage5_stage6_proposal_plan_lineage",
                high,
            ),
            define(
                AccountingInvariantId.STAGE7_STAGE6_EXECUTION_LINK,
                "optimization-execution",
                "execution references approved Stage 7 optimization and risk IDs",
                "_stage7_stage6_execution_link",
                high,
            ),
            define(
                AccountingInvariantId.TARGET_ACTUAL_HOLDINGS,
                "allocation-execution",
                "target weights are distinguished from actual ledger holdings",
                "_target_actual_holdings",
                medium,
            ),
        )


class CrossStageReconciliationEngine:
    """Evaluates immutable evidence; it never calls ledger or OMS mutation methods."""

    def __init__(self, registry: AccountingInvariantRegistry | None = None) -> None:
        self.registry = registry or AccountingInvariantRegistry()
        self._validators = {
            "_cash_journal": self._cash_journal,
            "_inventory_journal": self._inventory_journal,
            "_cost_basis_journal": self._cost_basis_journal,
            "_fees_journal": self._fees_journal,
            "_realized_pnl_journal": self._realized_pnl_journal,
            "_journal_hash_chain": self._journal_hash_chain,
            "_fill_cash_flow": self._fill_cash_flow,
            "_nav_cash_inventory": self._nav_cash_inventory,
            "_position_valuation": self._position_valuation,
            "_snapshot_ledger": self._snapshot_ledger,
            "_oms_fill_ledger": self._oms_fill_ledger,
            "_oms_order_quantity": self._oms_order_quantity,
            "_oms_inventory": self._oms_inventory,
            "_oms_transition_chain": self._oms_transition_chain,
            "_stage5_stage7_decision_lineage": self._stage5_stage7_decision_lineage,
            "_stage7_problem_result_lineage": self._stage7_problem_result_lineage,
            "_stage7_risk_validation_lineage": self._stage7_risk_validation_lineage,
            "_stage5_stage6_proposal_plan_lineage": self._stage5_stage6_proposal_plan_lineage,
            "_stage7_stage6_execution_link": self._stage7_stage6_execution_link,
            "_target_actual_holdings": self._target_actual_holdings,
        }

    def reconcile(self, evidence: ReconciliationEvidence) -> ReconciliationReport:
        results: list[InvariantResult] = []
        for definition in self.registry.definitions:
            validator = self._validators.get(definition.validator_key)
            if validator is None:
                result = self._indeterminate(
                    definition, f"no validator is registered for {definition.validator_key}"
                )
            else:
                result = validator(definition, evidence)
            results.append(result)
        ordered = tuple(sorted(results, key=lambda item: item.invariant_id.value))
        status = (
            InvariantStatus.FAIL
            if any(item.status is InvariantStatus.FAIL for item in ordered)
            else InvariantStatus.INDETERMINATE
            if any(item.status is InvariantStatus.INDETERMINATE for item in ordered)
            else InvariantStatus.PASS
        )
        payload = {
            "registry_version": self.registry.VERSION,
            "results": ordered,
        }
        report_id = sha256(canonical_json_bytes(payload)).hexdigest()
        return ReconciliationReport(report_id, self.registry.VERSION, status, ordered)

    @staticmethod
    def _indeterminate(definition: InvariantDefinition, diagnostic: str) -> InvariantResult:
        return InvariantResult(
            definition.invariant_id,
            InvariantStatus.INDETERMINATE,
            definition.severity,
            None,
            None,
            None,
            definition.tolerance,
            diagnostic,
        )

    @staticmethod
    def _numeric(
        definition: InvariantDefinition,
        expected: Decimal,
        actual: Decimal,
        diagnostic: str,
    ) -> InvariantResult:
        residual = actual - expected
        status = (
            InvariantStatus.PASS
            if abs(residual) <= definition.tolerance
            else InvariantStatus.FAIL
        )
        return InvariantResult(
            definition.invariant_id,
            status,
            definition.severity,
            str(expected),
            str(actual),
            residual,
            definition.tolerance,
            diagnostic,
        )

    @staticmethod
    def _logical(
        definition: InvariantDefinition, expected: str, actual: str, passed: bool, diagnostic: str
    ) -> InvariantResult:
        return InvariantResult(
            definition.invariant_id,
            InvariantStatus.PASS if passed else InvariantStatus.FAIL,
            definition.severity,
            expected,
            actual,
            None,
            definition.tolerance,
            diagnostic,
        )

    def _cash_journal(
        self, definition: InvariantDefinition, evidence: ReconciliationEvidence
    ) -> InvariantResult:
        if evidence.ledger_state is None or evidence.journal is None:
            return self._indeterminate(
                definition, "ledger state or journal snapshot is missing"
            )
        expected = sum(
            (item.cash_delta for item in evidence.journal.transactions), Decimal(0)
        )
        return self._numeric(
            definition,
            expected,
            evidence.ledger_state.cash.total,
            "journal cash deltas reconcile to ledger cash",
        )

    def _inventory_journal(
        self, definition: InvariantDefinition, evidence: ReconciliationEvidence
    ) -> InvariantResult:
        if evidence.ledger_state is None or evidence.journal is None:
            return self._indeterminate(
                definition, "ledger state or journal snapshot is missing"
            )
        expected: dict[str, Decimal] = {}
        for item in evidence.journal.transactions:
            if item.instrument_id is not None:
                expected[item.instrument_id] = (
                    expected.get(item.instrument_id, Decimal(0)) + item.quantity_delta
                )
        actual = {
            str(item.instrument_id): item.quantity
            for item in evidence.ledger_state.positions
        }
        residual = self._mapping_residual(expected, actual)
        return InvariantResult(
            definition.invariant_id,
            InvariantStatus.PASS
            if residual <= definition.tolerance
            else InvariantStatus.FAIL,
            definition.severity,
            str(tuple(sorted(expected.items()))),
            str(tuple(sorted(actual.items()))),
            residual,
            definition.tolerance,
            "per-instrument journal quantities reconcile to ledger inventory",
        )

    def _cost_basis_journal(
        self, definition: InvariantDefinition, evidence: ReconciliationEvidence
    ) -> InvariantResult:
        if evidence.ledger_state is None or evidence.journal is None:
            return self._indeterminate(
                definition, "ledger state or journal snapshot is missing"
            )
        expected: dict[str, Decimal] = {}
        for item in evidence.journal.transactions:
            if item.instrument_id is not None:
                expected[item.instrument_id] = (
                    expected.get(item.instrument_id, Decimal(0))
                    + item.cost_basis_delta
                )
        actual = {
            str(item.instrument_id): item.cost_basis
            for item in evidence.ledger_state.positions
        }
        residual = self._mapping_residual(expected, actual)
        return InvariantResult(
            definition.invariant_id,
            InvariantStatus.PASS
            if residual <= definition.tolerance
            else InvariantStatus.FAIL,
            definition.severity,
            str(tuple(sorted(expected.items()))),
            str(tuple(sorted(actual.items()))),
            residual,
            definition.tolerance,
            "per-instrument journal cost basis reconciles to ledger positions",
        )

    @staticmethod
    def _mapping_residual(
        expected: dict[str, Decimal], actual: dict[str, Decimal]
    ) -> Decimal:
        keys = set(expected) | set(actual)
        return sum(
            (
                abs(expected.get(key, Decimal(0)) - actual.get(key, Decimal(0)))
                for key in keys
            ),
            Decimal(0),
        )

    def _fees_journal(
        self, definition: InvariantDefinition, evidence: ReconciliationEvidence
    ) -> InvariantResult:
        if evidence.ledger_state is None or evidence.journal is None:
            return self._indeterminate(
                definition, "ledger state or journal snapshot is missing"
            )
        expected = sum(
            (item.fee_amount for item in evidence.journal.transactions), Decimal(0)
        )
        return self._numeric(
            definition,
            expected,
            evidence.ledger_state.total_fees,
            "journal fees reconcile to ledger fees",
        )

    def _realized_pnl_journal(
        self, definition: InvariantDefinition, evidence: ReconciliationEvidence
    ) -> InvariantResult:
        if evidence.ledger_state is None or evidence.journal is None:
            return self._indeterminate(
                definition, "ledger state or journal snapshot is missing"
            )
        expected = sum(
            (item.realized_pnl_delta for item in evidence.journal.transactions),
            Decimal(0),
        )
        return self._numeric(
            definition,
            expected,
            evidence.ledger_state.realized_pnl,
            "journal realized PnL reconciles to ledger realized PnL",
        )

    def _nav_cash_inventory(
        self, definition: InvariantDefinition, evidence: ReconciliationEvidence
    ) -> InvariantResult:
        snapshot = evidence.account_snapshot
        if snapshot is None:
            return self._indeterminate(
                definition, "account valuation snapshot is missing"
            )
        expected = snapshot.cash.total + snapshot.inventory_value
        return self._numeric(
            definition,
            expected,
            snapshot.nav.amount,
            "NAV equals cash plus marked inventory value",
        )

    def _position_valuation(
        self, definition: InvariantDefinition, evidence: ReconciliationEvidence
    ) -> InvariantResult:
        snapshot = evidence.account_snapshot
        if snapshot is None:
            return self._indeterminate(
                definition, "account valuation snapshot is missing"
            )
        expected = sum(
            (item.market_value or Decimal(0) for item in snapshot.positions),
            Decimal(0),
        )
        return self._numeric(
            definition,
            expected,
            snapshot.inventory_value,
            "snapshot inventory value equals the sum of marked positions",
        )

    def _snapshot_ledger(
        self, definition: InvariantDefinition, evidence: ReconciliationEvidence
    ) -> InvariantResult:
        account = evidence.account
        state = evidence.ledger_state
        snapshot = evidence.account_snapshot
        if account is None or state is None or snapshot is None:
            return self._indeterminate(
                definition, "account, ledger state or account snapshot is missing"
            )
        ledger_positions = {
            str(item.instrument_id): (
                item.quantity,
                item.cost_basis,
                item.realized_pnl,
            )
            for item in state.positions
        }
        snapshot_positions = {
            str(item.instrument_id): (
                item.quantity,
                item.cost_basis,
                item.realized_pnl,
            )
            for item in snapshot.positions
        }
        expected_unrealized = sum(
            (item.unrealized_pnl or Decimal(0) for item in snapshot.positions),
            Decimal(0),
        )
        expected_inventory = sum(
            (item.market_value or Decimal(0) for item in snapshot.positions),
            Decimal(0),
        )
        passed = (
            snapshot.account_id == account.account_id
            and snapshot.configuration_hash == account.configuration_hash
            and snapshot.cash == state.cash
            and snapshot.ledger_sequence == state.ledger_sequence
            and snapshot.realized_pnl == state.realized_pnl
            and snapshot.total_fees == state.total_fees
            and snapshot.inventory_value == expected_inventory
            and snapshot.unrealized_pnl == expected_unrealized
            and ledger_positions == snapshot_positions
        )
        return self._logical(
            definition,
            "account and authoritative ledger state",
            "marked account snapshot",
            passed,
            "snapshot identity and accounting fields reconcile to the ledger",
        )

    def _oms_fill_ledger(
        self, definition: InvariantDefinition, evidence: ReconciliationEvidence
    ) -> InvariantResult:
        state = evidence.ledger_state
        fills = evidence.oms_fills
        initial_ids = evidence.oms_initial_applied_fill_ids
        if state is None or fills is None or initial_ids is None:
            return self._indeterminate(
                definition,
                "ledger, OMS fills or initial applied-fill baseline is missing",
            )
        fill_ids = [str(item.fill_id) for item in fills]
        duplicates = len(fill_ids) != len(set(fill_ids))
        applied = dict(state.applied_fills)
        missing = sorted(set(fill_ids) - set(applied))
        conflicting = sorted(
            str(item.fill_id)
            for item in fills
            if applied.get(str(item.fill_id))
            != sha256(canonical_json_bytes(item)).hexdigest()
        )
        untracked = sorted(set(applied) - set(fill_ids) - set(initial_ids))
        passed = not (duplicates or missing or conflicting or untracked)
        diagnostic = (
            f"duplicate={duplicates}; missing={missing}; "
            f"conflicting={conflicting}; untracked={untracked}"
        )
        return self._logical(
            definition,
            "OMS fill IDs and digests",
            "ledger applied-fill IDs and digests",
            passed,
            diagnostic,
        )

    def _oms_order_quantity(
        self, definition: InvariantDefinition, evidence: ReconciliationEvidence
    ) -> InvariantResult:
        orders = evidence.oms_orders
        fills = evidence.oms_fills
        if orders is None or fills is None:
            return self._indeterminate(
                definition, "OMS order or fill evidence is missing"
            )
        fill_quantities: dict[str, Decimal] = {}
        fill_ids: dict[str, set[str]] = {}
        for item in fills:
            order_id = str(item.order_id)
            fill_quantities[order_id] = (
                fill_quantities.get(order_id, Decimal(0))
                + item.fill_quantity.amount
            )
            fill_ids.setdefault(order_id, set()).add(str(item.fill_id))
        mismatches: list[str] = []
        for order in orders:
            order_id = str(order.intent.order_id)
            if (
                fill_quantities.get(order_id, Decimal(0))
                != order.cumulative_filled_quantity.amount
            ):
                mismatches.append(f"{order_id}:quantity")
            if fill_ids.get(order_id, set()) != set(order.fill_ids):
                mismatches.append(f"{order_id}:fill_ids")
        known_orders = {str(item.intent.order_id) for item in orders}
        if any(order_id not in known_orders for order_id in fill_quantities):
            mismatches.append("fill references unknown order")
        return self._logical(
            definition,
            "OMS cumulative quantities and fill IDs",
            "aggregated fill records",
            not mismatches,
            "; ".join(sorted(mismatches)) or "OMS quantities and fill IDs reconcile",
        )

    def _stage5_stage7_decision_lineage(
        self, definition: InvariantDefinition, evidence: ReconciliationEvidence
    ) -> InvariantResult:
        problem = evidence.optimization_problem
        decisions = evidence.strategy_decisions
        if problem is None or decisions is None:
            return self._indeterminate(
                definition, "Stage 7 problem or Stage 5 decision evidence is missing"
            )
        by_id = {item.decision_id: item for item in decisions}
        mismatches: list[str] = []
        for eligibility in problem.eligibility:
            decision_id = eligibility.source_decision_id
            if decision_id is None:
                if eligibility.valid:
                    mismatches.append(
                        f"{eligibility.instrument_id}:missing decision ID"
                    )
                continue
            decision = by_id.get(decision_id)
            if decision is None:
                mismatches.append(
                    f"{eligibility.instrument_id}:unresolved decision ID"
                )
                continue
            if (
                decision.instrument_id != eligibility.instrument_id
                or decision.feature_result_id
                != eligibility.source_feature_result_id
                or decision.decision_ts_ns.value
                > problem.decision_timestamp.value
            ):
                mismatches.append(
                    f"{eligibility.instrument_id}:decision/feature lineage mismatch"
                )
        return self._logical(
            definition,
            "Stage 5 decisions referenced by Stage 7 eligibility",
            "resolved eligibility source IDs",
            not mismatches,
            "; ".join(sorted(mismatches))
            or "Stage 5 decision and feature lineage reconciles",
        )

    def _stage7_problem_result_lineage(
        self, definition: InvariantDefinition, evidence: ReconciliationEvidence
    ) -> InvariantResult:
        problem = evidence.optimization_problem
        result = evidence.optimization_result
        if problem is None or result is None:
            return self._indeterminate(
                definition, "Stage 7 problem or optimization result is missing"
            )
        result_universe = tuple(
            item.instrument_id for item in result.target_weights
        )
        problem_universe = tuple(
            item.instrument_id for item in problem.eligibility
        )
        passed = (
            result.input_snapshot_id == problem.input_snapshot_id
            and result.decision_timestamp == problem.decision_timestamp
            and result.portfolio_id == problem.portfolio_state.portfolio_id
            and result_universe == problem_universe
        )
        return self._logical(
            definition,
            problem.input_snapshot_id,
            result.input_snapshot_id,
            passed,
            "optimizer result identity, timestamp, portfolio and universe match",
        )

    def _stage7_risk_validation_lineage(
        self, definition: InvariantDefinition, evidence: ReconciliationEvidence
    ) -> InvariantResult:
        result = evidence.optimization_result
        report = evidence.risk_validation_report
        if result is None or report is None:
            return self._indeterminate(
                definition, "optimizer result or independent risk report is missing"
            )
        passed = (
            report.optimization_id == result.optimization_id
            and report.input_snapshot_id == result.input_snapshot_id
            and report.decision_timestamp == result.decision_timestamp
            and report.portfolio_id == result.portfolio_id
        )
        return self._logical(
            definition,
            result.optimization_id,
            report.optimization_id,
            passed,
            "risk report references the exact optimizer result and input snapshot",
        )

    def _stage5_stage6_proposal_plan_lineage(
        self, definition: InvariantDefinition, evidence: ReconciliationEvidence
    ) -> InvariantResult:
        proposal = evidence.target_proposal
        plan = evidence.rebalance_plan
        if proposal is None or plan is None:
            return self._indeterminate(
                definition, "Stage 5 proposal or Stage 6 rebalance plan is missing"
            )
        intents = plan.sell_intents + plan.buy_intents
        passed = (
            plan.proposal_id == proposal.proposal_id
            and plan.decision_ts_ns == proposal.decision_ts_ns
            and plan.eligible_execution_ts_ns == proposal.eligible_execution_ts_ns
            and plan.dataset_revision_id == str(proposal.dataset_revision_id)
            and all(
                item.proposal_id == proposal.proposal_id
                and item.decision_ts_ns == proposal.decision_ts_ns
                and item.eligible_execution_timestamp_ns
                == proposal.eligible_execution_ts_ns
                and item.dataset_revision_id == proposal.dataset_revision_id
                for item in intents
            )
        )
        return self._logical(
            definition,
            proposal.proposal_id,
            plan.proposal_id,
            passed,
            "Stage 6 plan and intents retain Stage 5 proposal lineage",
        )

    def _stage7_stage6_execution_link(
        self, definition: InvariantDefinition, evidence: ReconciliationEvidence
    ) -> InvariantResult:
        result = evidence.optimization_result
        risk = evidence.risk_validation_report
        plan = evidence.rebalance_plan
        if result is None or risk is None or plan is None:
            return self._indeterminate(
                definition, "optimizer result, risk report or execution plan is missing"
            )
        if risk.decision is not RiskDecision.APPROVED:
            return self._logical(
                definition,
                "approved Stage 7 risk decision",
                risk.decision.value,
                False,
                "execution plan exists despite a non-approved Stage 7 risk decision",
            )
        plan_optimization_id = getattr(plan, "optimization_id", None)
        plan_validation_id = getattr(plan, "risk_validation_id", None)
        if plan_optimization_id is None or plan_validation_id is None:
            return self._indeterminate(
                definition,
                "accepted Stage 6 plan and intent contracts lack Stage 7 IDs",
            )
        passed = (
            plan_optimization_id == result.optimization_id
            and plan_validation_id == risk.validation_id
        )
        return self._logical(
            definition,
            result.optimization_id,
            str(plan_optimization_id),
            passed,
            "Stage 6 plan references approved Stage 7 optimization and risk IDs",
        )

    def _target_actual_holdings(
        self, definition: InvariantDefinition, evidence: ReconciliationEvidence
    ) -> InvariantResult:
        proposal = evidence.target_proposal
        snapshot = evidence.account_snapshot
        if proposal is None or snapshot is None:
            return self._indeterminate(
                definition, "target proposal or actual account snapshot is missing"
            )
        if snapshot.nav.amount <= 0:
            return self._indeterminate(
                definition, "nonpositive NAV prevents actual weight calculation"
            )
        target = {
            str(instrument_id): weight.value
            for instrument_id, weight in proposal.weights
        }
        actual = {
            str(position.instrument_id): (
                position.market_value or Decimal(0)
            )
            / snapshot.nav.amount
            for position in snapshot.positions
        }
        keys = set(target) | set(actual)
        differences = {
            key: target.get(key, Decimal(0)) - actual.get(key, Decimal(0))
            for key in keys
        }
        residual = sum(
            (abs(value) for value in differences.values()), Decimal(0)
        )
        return InvariantResult(
            definition.invariant_id,
            InvariantStatus.INDETERMINATE,
            definition.severity,
            str(tuple(sorted(target.items()))),
            str(tuple(sorted(actual.items()))),
            residual,
            definition.tolerance,
            "target-to-actual differences are execution shortfall context when fills are partial or incomplete",
        )

    def _journal_hash_chain(
        self, definition: InvariantDefinition, evidence: ReconciliationEvidence
    ) -> InvariantResult:
        journal = evidence.journal
        if journal is None:
            return self._indeterminate(definition, "ledger journal snapshot is missing")
        previous_hash = "0" * 64
        mismatches: list[str] = []
        if (
            evidence.ledger_state is not None
            and len(journal.transactions) != evidence.ledger_state.ledger_sequence
        ):
            mismatches.append("journal/ledger sequence mismatch")
        for index, transaction in enumerate(journal.transactions, start=1):
            if transaction.ledger_sequence != index:
                mismatches.append(f"sequence:{index}")
            if transaction.previous_record_hash != previous_hash:
                mismatches.append(f"predecessor:{index}")
            payload = {
                "transaction_id": transaction.transaction_id,
                "transaction_type": transaction.transaction_type,
                "account_id": transaction.account_id,
                "event_id": transaction.event_id,
                "order_id": transaction.order_id,
                "fill_id": transaction.fill_id,
                "instrument_id": transaction.instrument_id,
                "timestamp_ns": transaction.timestamp_ns,
                "quantity_delta": transaction.quantity_delta,
                "cash_delta": transaction.cash_delta,
                "fee_amount": transaction.fee_amount,
                "cost_basis_delta": transaction.cost_basis_delta,
                "realized_pnl_delta": transaction.realized_pnl_delta,
                "source_reference": transaction.source_reference,
                "idempotency_key": transaction.idempotency_key,
                "ledger_sequence": transaction.ledger_sequence,
                "previous_state_digest": transaction.previous_state_digest,
                "resulting_state_digest": transaction.resulting_state_digest,
                "previous_record_hash": transaction.previous_record_hash,
                "correction_of_transaction_id": transaction.correction_of_transaction_id,
                "correction_reason": transaction.correction_reason,
            }
            calculated = sha256(canonical_json_bytes(payload)).hexdigest()
            if calculated != transaction.record_hash:
                mismatches.append(f"record-hash:{index}")
            previous_hash = transaction.record_hash
        return self._logical(
            definition,
            "contiguous sequence and valid hash chain",
            "journal transaction sequence and hashes",
            not mismatches,
            "; ".join(mismatches) or "journal sequence and hash chain reconcile",
        )

    def _fill_cash_flow(
        self, definition: InvariantDefinition, evidence: ReconciliationEvidence
    ) -> InvariantResult:
        journal = evidence.journal
        fills = evidence.oms_fills
        if journal is None or fills is None:
            return self._indeterminate(
                definition, "journal or OMS fill evidence is missing"
            )
        transactions_by_fill: dict[str, Decimal] = {}
        for transaction in journal.transactions:
            if transaction.fill_id is not None:
                transactions_by_fill[transaction.fill_id] = (
                    transactions_by_fill.get(transaction.fill_id, Decimal(0))
                    + transaction.cash_delta
                )
        fill_ids = {str(item.fill_id) for item in fills}
        mismatches = sorted(set(transactions_by_fill) - fill_ids)
        for fill in fills:
            gross = fill.fill_quantity.amount * fill.fill_price.amount
            expected = (
                -(gross + fill.fee)
                if fill.side.value == "BUY"
                else gross - fill.fee
            )
            actual = transactions_by_fill.get(str(fill.fill_id))
            if actual is None or abs(actual - expected) > definition.tolerance:
                mismatches.append(str(fill.fill_id))
        return self._logical(
            definition,
            "per-fill signed notional less commission",
            str(tuple(sorted(transactions_by_fill.items()))),
            not mismatches,
            "; ".join(sorted(mismatches))
            or "each fill cash flow reconciles to its ledger transaction",
        )

    def _oms_inventory(
        self, definition: InvariantDefinition, evidence: ReconciliationEvidence
    ) -> InvariantResult:
        state = evidence.ledger_state
        fills = evidence.oms_fills
        initial = evidence.oms_initial_positions
        if state is None or fills is None or initial is None:
            return self._indeterminate(
                definition, "ledger, fills or initial-position baseline is missing"
            )
        expected = {
            str(item.instrument_id): item.quantity for item in initial
        }
        for fill in fills:
            key = str(fill.instrument_id)
            signed = (
                fill.fill_quantity.amount
                if fill.side.value == "BUY"
                else -fill.fill_quantity.amount
            )
            expected[key] = expected.get(key, Decimal(0)) + signed
        actual = {
            str(item.instrument_id): item.quantity for item in state.positions
        }
        residual = self._mapping_residual(expected, actual)
        return InvariantResult(
            definition.invariant_id,
            InvariantStatus.PASS
            if residual <= definition.tolerance
            else InvariantStatus.FAIL,
            definition.severity,
            str(tuple(sorted(expected.items()))),
            str(tuple(sorted(actual.items()))),
            residual,
            definition.tolerance,
            "initial inventory plus signed OMS fills reconciles to ledger inventory",
        )

    def _oms_transition_chain(
        self, definition: InvariantDefinition, evidence: ReconciliationEvidence
    ) -> InvariantResult:
        transitions = evidence.oms_transitions
        orders = evidence.oms_orders
        if transitions is None or orders is None:
            return self._indeterminate(
                definition, "OMS transition or order evidence is missing"
            )
        known_orders = {str(item.intent.order_id) for item in orders}
        if known_orders and not transitions:
            return self._logical(
                definition,
                "one ordered transition chain per OMS order",
                "no transition records",
                False,
                "OMS orders exist but transition history is missing",
            )
        previous_by_order: dict[str, OrderTransition] = {}
        seen_events: set[tuple[str, str]] = set()
        mismatches: list[str] = []
        for transition in transitions:
            key = transition.order_id
            if key not in known_orders:
                mismatches.append(f"{key}:transition-without-order")
            event_key = (key, transition.event_id)
            if event_key in seen_events:
                mismatches.append(f"{key}:duplicate-event:{transition.event_id}")
            seen_events.add(event_key)
            previous = previous_by_order.get(key)
            if previous is None:
                if transition.previous_state is not None:
                    mismatches.append(f"{key}:missing-initial-transition")
            elif (
                transition.previous_state is not previous.next_state
                or transition.timestamp_ns.value < previous.timestamp_ns.value
                or transition.filled_quantity_before
                != previous.filled_quantity_after
                or transition.leaves_quantity_before
                != previous.leaves_quantity_after
            ):
                mismatches.append(f"{key}:discontinuous-transition")
            previous_by_order[key] = transition
        return self._logical(
            definition,
            "one ordered continuous transition chain per order",
            str(
                tuple(
                    (item.order_id, item.event_id, item.next_state.value)
                    for item in transitions
                )
            ),
            not mismatches,
            "; ".join(mismatches)
            or "OMS transition history is continuous and free of duplicate events",
        )
