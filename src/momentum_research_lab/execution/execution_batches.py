"""Deterministic execution-batch construction after sell processing."""

from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.orders import OrderIntent
from momentum_research_lab.domain.primitives import Money, Price
from momentum_research_lab.execution.cash_constraints import CashScalingResult, scale_buy_intents
from momentum_research_lab.execution.config import ExecutionConfig
from momentum_research_lab.execution.rebalance import RebalancePlan
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


@dataclass(frozen=True, slots=True)
class ExecutionBatch:
    batch_id: str
    account_id: str
    proposal_id: str
    decision_timestamp_ns: int
    execution_timestamp_ns: int
    dataset_revision_id: str
    ordered_sell_intents: tuple[OrderIntent, ...]
    scaled_buy_intents: tuple[OrderIntent, ...]
    buy_rejections: tuple[object, ...]
    post_sell_available_cash: Money
    cash_scaling_factor: Decimal
    required_buy_cash: Decimal
    residual_cash: Decimal
    discarded_buy_quantities: tuple[tuple[InstrumentId, Decimal], ...]


def build_execution_batch(
    plan: RebalancePlan,
    post_sell_available_cash: Money,
    execution_prices: dict[InstrumentId, Price],
    config: ExecutionConfig,
) -> tuple[ExecutionBatch, CashScalingResult]:
    if post_sell_available_cash.currency != Money(Decimal(0), post_sell_available_cash.currency).currency:
        raise ValueError("invalid cash currency")
    scaling = scale_buy_intents(
        plan.buy_intents, post_sell_available_cash, execution_prices, config
    )
    payload = {
        "plan_id": plan.plan_id,
        "post_sell_available_cash": post_sell_available_cash,
        "execution_prices": tuple(sorted(execution_prices.items(), key=lambda item: str(item[0]))),
        "cash_scaling_factor": scaling.scaling_factor,
        "scaled_buy_intents": scaling.scaled_buy_intents,
        "buy_rejections": scaling.rejected_buys,
    }
    batch_id = sha256(canonical_json_bytes(payload)).hexdigest()
    batch = ExecutionBatch(
        batch_id,
        plan.account_id,
        plan.proposal_id,
        plan.decision_ts_ns.value,
        plan.eligible_execution_ts_ns.value,
        plan.dataset_revision_id,
        plan.sell_intents,
        scaling.scaled_buy_intents,
        scaling.rejected_buys,
        post_sell_available_cash,
        scaling.scaling_factor,
        scaling.required_cash,
        scaling.residual_cash,
        scaling.discarded_quantities,
    )
    return batch, scaling
