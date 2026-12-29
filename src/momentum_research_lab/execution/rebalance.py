"""Immutable rebalance plan and instrument-level planning rejections."""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.orders import OrderIntent
from momentum_research_lab.domain.primitives import Currency, TimestampNs


class PlanningRejectionCode(StrEnum):
    INVALID_INSTRUMENT = "INVALID_INSTRUMENT"
    INACTIVE_INSTRUMENT = "INACTIVE_INSTRUMENT"
    UNKNOWN_HISTORICAL_CONSTRAINTS = "UNKNOWN_HISTORICAL_CONSTRAINTS"
    INVALID_QUANTITY_STEP = "INVALID_QUANTITY_STEP"
    BELOW_MINIMUM_QUANTITY = "BELOW_MINIMUM_QUANTITY"
    BELOW_MINIMUM_NOTIONAL = "BELOW_MINIMUM_NOTIONAL"
    ABOVE_MAXIMUM_QUANTITY = "ABOVE_MAXIMUM_QUANTITY"
    ABOVE_MAXIMUM_NOTIONAL = "ABOVE_MAXIMUM_NOTIONAL"
    MISSING_DECISION_PRICE = "MISSING_DECISION_PRICE"
    INSUFFICIENT_CASH = "INSUFFICIENT_CASH"


@dataclass(frozen=True, slots=True)
class PlanningRejection:
    instrument_id: InstrumentId
    code: PlanningRejectionCode
    reason: str
    metadata_revision_id: str | None = None

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError("planning rejection requires a reason")


@dataclass(frozen=True, slots=True)
class RebalancePlan:
    plan_id: str
    account_id: str
    proposal_id: str
    decision_ts_ns: TimestampNs
    eligible_execution_ts_ns: TimestampNs
    dataset_revision_id: str
    sell_intents: tuple[OrderIntent, ...]
    buy_intents: tuple[OrderIntent, ...]
    rejections: tuple[PlanningRejection, ...]
    decision_nav: Decimal
    account_currency: Currency
    configuration_hash: str
    same_timestamp_phase_ordered: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.same_timestamp_phase_ordered, bool):
            raise TypeError("same_timestamp_phase_ordered must be boolean")
        if self.eligible_execution_ts_ns.value < self.decision_ts_ns.value:
            raise ValueError("rebalance execution cannot precede its decision boundary")
        if (
            self.eligible_execution_ts_ns == self.decision_ts_ns
        ) != self.same_timestamp_phase_ordered:
            raise ValueError("same-timestamp execution requires explicit phase-order authorization")
        if not self.account_id.strip() or not self.dataset_revision_id.strip():
            raise ValueError("rebalance account and dataset revision must be nonempty")
        for name in ("plan_id", "proposal_id", "configuration_hash"):
            value = getattr(self, name)
            if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
                raise ValueError(f"{name} must be lowercase SHA-256")
        if not self.decision_nav.is_finite() or self.decision_nav <= 0:
            raise ValueError("rebalance decision NAV must be finite and positive")
        sell_ids = tuple(str(item.instrument_id) for item in self.sell_intents)
        buy_ids = tuple(str(item.instrument_id) for item in self.buy_intents)
        if sell_ids != tuple(sorted(sell_ids)) or len(sell_ids) != len(set(sell_ids)):
            raise ValueError("sell intents must be unique and canonically ordered")
        if buy_ids != tuple(sorted(buy_ids)) or len(buy_ids) != len(set(buy_ids)):
            raise ValueError("buy intents must be unique and canonically ordered")
        if set(sell_ids).intersection(buy_ids):
            raise ValueError("one instrument cannot have opposing orders in a rebalance batch")
