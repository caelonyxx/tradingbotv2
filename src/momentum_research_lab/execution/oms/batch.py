"""Deterministic execution-batch state and immutable post-execution results."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import Money, Quantity, TimestampNs
from momentum_research_lab.engine.scheduler.scheduler import SchedulerStep
from momentum_research_lab.execution.execution_batches import ExecutionBatch
from momentum_research_lab.execution.oms.execution_reports import OrderExecutionReport
from momentum_research_lab.execution.oms.models import OrderRejectionCode
from momentum_research_lab.execution.prices import ExecutionPrice
from momentum_research_lab.portfolio.ledger import LedgerState
from momentum_research_lab.portfolio.snapshots import AccountSnapshot

if TYPE_CHECKING:
    from momentum_research_lab.execution.oms.reconciliation import OmsReconciliation


@dataclass(frozen=True, slots=True)
class BuyAffordabilityDecision:
    order_id: str
    timestamp_ns: TimestampNs
    accepted_quantity: Quantity | None
    rejection_code: OrderRejectionCode | None
    reason: str | None
    transition_id: str

    def __post_init__(self) -> None:
        if not self.order_id.strip() or not self.transition_id.strip():
            raise ValueError("buy affordability decision identity must be nonempty")
        if (self.accepted_quantity is None) == (self.rejection_code is None):
            raise ValueError("buy decision must either accept a quantity or reject with a code")
        if self.accepted_quantity is not None and self.accepted_quantity.amount <= 0:
            raise ValueError("accepted buy quantity must be positive")
        if self.rejection_code is not None and (self.reason is None or not self.reason.strip()):
            raise ValueError("rejected buy decision requires a reason")


@dataclass(frozen=True, slots=True)
class BatchCashSnapshot:
    batch_id: str
    available_cash: Money

    def __post_init__(self) -> None:
        if not self.batch_id.strip():
            raise ValueError("post-sell cash snapshot requires a batch ID")


@dataclass(frozen=True, slots=True)
class PendingBatchPlan:
    batch: ExecutionBatch
    timestamp_ns: TimestampNs
    sell_order_ids: tuple[str, ...]
    buy_order_ids: tuple[str, ...]
    all_order_ids: tuple[str, ...]
    price_references: tuple[tuple[InstrumentId, ExecutionPrice], ...]
    pending_event_ids: tuple[str, ...]
    events: tuple[EventEnvelope, ...] = ()
    scheduler_steps: tuple[SchedulerStep, ...] = ()
    accepted_buy_quantities: tuple[tuple[str, Quantity], ...] = ()
    target_deviations: tuple[tuple[str, Quantity], ...] = ()
    actual_post_sell_cash: Money | None = None

    def __post_init__(self) -> None:
        if not self.batch.batch_id or self.timestamp_ns.value != self.batch.execution_timestamp_ns:
            raise ValueError("pending batch identity or execution timestamp is invalid")
        if len(self.pending_event_ids) != len(set(self.pending_event_ids)):
            raise ValueError("pending batch event IDs must be unique")
        if len(self.all_order_ids) != len(set(self.all_order_ids)):
            raise ValueError("batch order IDs must be unique")


@dataclass(frozen=True, slots=True)
class PostExecutionAccountSnapshot:
    account_id: str
    timestamp_ns: TimestampNs
    ledger_state: LedgerState
    ledger_state_digest: str
    valuation_snapshot: AccountSnapshot | None
    valuation_error: str | None

    def __post_init__(self) -> None:
        if not self.account_id.strip():
            raise ValueError("post-execution snapshot account ID must be nonempty")
        if len(self.ledger_state_digest) != 64:
            raise ValueError("post-execution snapshot digest must be SHA-256")


@dataclass(frozen=True, slots=True)
class BatchExecutionResult:
    batch_id: str
    execution_timestamp_ns: TimestampNs
    dataset_revision_id: str
    execution_config_hash: str
    events: tuple[EventEnvelope, ...]
    scheduler_steps: tuple[SchedulerStep, ...]
    order_reports: tuple[OrderExecutionReport, ...]
    accepted_buy_quantities: tuple[tuple[str, Quantity], ...]
    target_deviations: tuple[tuple[str, Quantity], ...]
    planned_post_sell_cash: Money
    actual_post_sell_cash: Money
    post_execution_snapshot: PostExecutionAccountSnapshot
    reconciliation: OmsReconciliation

    def __post_init__(self) -> None:
        if not self.batch_id.strip() or not self.dataset_revision_id.strip() or not self.execution_config_hash.strip():
            raise ValueError("batch execution result requires batch and execution provenance")
        if self.planned_post_sell_cash.currency != self.actual_post_sell_cash.currency:
            raise ValueError("planned and actual post-sell cash currencies must match")
        if self.post_execution_snapshot.timestamp_ns != self.execution_timestamp_ns:
            raise ValueError("post-execution snapshot timestamp differs from batch boundary")
        if self.post_execution_snapshot.account_id != self.post_execution_snapshot.ledger_state.account_id:
            raise ValueError("post-execution snapshot account identity is inconsistent")
        if len({str(item.event_id) for item in self.events}) != len(self.events):
            raise ValueError("batch execution result events must be unique")
        if len({item.order_id for item in self.order_reports}) != len(self.order_reports):
            raise ValueError("batch execution result order reports must be unique")
        if self.accepted_buy_quantities != tuple(sorted(self.accepted_buy_quantities)):
            raise ValueError("accepted buy quantities must be canonically ordered")
        if self.target_deviations != tuple(sorted(self.target_deviations)):
            raise ValueError("target deviations must be canonically ordered")
        if not self.reconciliation.reconciled:
            raise ValueError("batch execution result cannot contain failed reconciliation")
