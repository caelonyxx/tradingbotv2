"""Deterministic execution-batch construction after sell processing."""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from enum import StrEnum
from hashlib import sha256

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.orders import OrderIntent
from momentum_research_lab.domain.primitives import Money, Price
from momentum_research_lab.execution.cash_constraints import CashScalingResult, scale_buy_intents
from momentum_research_lab.execution.config import ExecutionConfig
from momentum_research_lab.execution.errors import MissingExecutionPriceError
from momentum_research_lab.execution.precision import MarketOrderConstraints, validate_market_order
from momentum_research_lab.execution.prices import ExecutionPrice
from momentum_research_lab.execution.rebalance import (
    PlanningRejection,
    PlanningRejectionCode,
    RebalancePlan,
)
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


class ExecutionBatchStatus(StrEnum):
    READY = "READY"


@dataclass(frozen=True, slots=True)
class ExecutionBatch:
    batch_id: str
    account_id: str
    proposal_id: str
    decision_timestamp_ns: int
    execution_timestamp_ns: int
    dataset_revision_id: str
    ordered_sell_intents: tuple[OrderIntent, ...]
    eligible_sell_intents: tuple[OrderIntent, ...]
    sell_rejections: tuple[PlanningRejection, ...]
    original_buy_intents: tuple[OrderIntent, ...]
    scaled_buy_intents: tuple[OrderIntent, ...]
    buy_rejections: tuple[PlanningRejection, ...]
    execution_price_references: tuple[tuple[InstrumentId, ExecutionPrice], ...]
    post_sell_available_cash: Money
    cash_scaling_factor: Decimal
    original_required_buy_cash: Decimal
    required_buy_cash: Decimal
    residual_cash: Decimal
    execution_config_hash: str
    attempted_scaled_buy_quantities: tuple[tuple[InstrumentId, Decimal], ...]
    discarded_buy_quantities: tuple[tuple[InstrumentId, Decimal], ...]
    status: ExecutionBatchStatus = ExecutionBatchStatus.READY
    same_timestamp_phase_ordered: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.same_timestamp_phase_ordered, bool):
            raise TypeError("same_timestamp_phase_ordered must be boolean")
        if self.execution_timestamp_ns < self.decision_timestamp_ns:
            raise ValueError("execution batch cannot execute before its decision")
        if (
            self.execution_timestamp_ns == self.decision_timestamp_ns
        ) != self.same_timestamp_phase_ordered:
            raise ValueError("same-timestamp execution requires explicit phase-order authorization")


def _validate_sell_intents(
    plan: RebalancePlan,
    execution_prices: dict[InstrumentId, ExecutionPrice],
    config: ExecutionConfig,
) -> tuple[tuple[OrderIntent, ...], tuple[PlanningRejection, ...]]:
    eligible: list[OrderIntent] = []
    rejected: list[PlanningRejection] = []
    with localcontext() as ctx:
        ctx.prec = 34
        slippage = config.slippage_bps / Decimal("10000")
        for intent in plan.sell_intents:
            reason: str | None
            if intent.quantity_step is None:
                reason = "sell intent lacks validated quantity step"
            else:
                reference = execution_prices[intent.instrument_id].price
                fill_price = reference.amount * (Decimal(1) - slippage)
                constraints = MarketOrderConstraints(
                    intent.quantity_step.amount,
                    None if intent.minimum_quantity is None else intent.minimum_quantity.amount,
                    None if intent.maximum_quantity is None else intent.maximum_quantity.amount,
                    intent.minimum_notional,
                    intent.maximum_notional,
                )
                reason = validate_market_order(
                    intent.requested_quantity.amount, Price(fill_price), constraints
                )
            if reason is None:
                eligible.append(intent)
                continue
            lowered = reason.lower()
            if "minimum quantity" in lowered:
                code = PlanningRejectionCode.BELOW_MINIMUM_QUANTITY
            elif "minimum notional" in lowered:
                code = PlanningRejectionCode.BELOW_MINIMUM_NOTIONAL
            elif "maximum quantity" in lowered:
                code = PlanningRejectionCode.ABOVE_MAXIMUM_QUANTITY
            elif "maximum notional" in lowered:
                code = PlanningRejectionCode.ABOVE_MAXIMUM_NOTIONAL
            else:
                code = PlanningRejectionCode.INVALID_QUANTITY_STEP
            rejected.append(
                PlanningRejection(intent.instrument_id, code, reason, intent.metadata_revision_id)
            )
    return tuple(eligible), tuple(sorted(rejected, key=lambda item: str(item.instrument_id)))


def build_execution_batch(
    plan: RebalancePlan,
    post_sell_available_cash: Money,
    execution_prices: dict[InstrumentId, ExecutionPrice],
    config: ExecutionConfig,
) -> tuple[ExecutionBatch, CashScalingResult]:
    if post_sell_available_cash.currency != plan.account_currency:
        raise ValueError("post-sale cash currency differs from the portfolio account")
    required_ids = tuple(
        sorted(
            {intent.instrument_id for intent in plan.sell_intents + plan.buy_intents},
            key=str,
        )
    )
    for instrument_id in required_ids:
        reference = execution_prices.get(instrument_id)
        if reference is None:
            raise MissingExecutionPriceError(
                f"missing eligible next-open price for {instrument_id}"
            )
        if reference.timestamp_ns.value != plan.eligible_execution_ts_ns.value:
            raise MissingExecutionPriceError(
                f"execution price timestamp mismatch for {instrument_id}"
            )
        if str(reference.dataset_revision_id) != plan.dataset_revision_id:
            raise MissingExecutionPriceError(
                f"execution price dataset revision mismatch for {instrument_id}"
            )
    eligible_sells, sell_rejections = _validate_sell_intents(plan, execution_prices, config)
    scaling = scale_buy_intents(
        plan.buy_intents, post_sell_available_cash, execution_prices, config
    )
    ordered_price_refs = tuple(
        sorted(
            ((key, execution_prices[key]) for key in required_ids),
            key=lambda item: str(item[0]),
        )
    )
    payload = {
        "plan_id": plan.plan_id,
        "eligible_sell_intents": eligible_sells,
        "sell_rejections": sell_rejections,
        "post_sell_available_cash": post_sell_available_cash,
        "execution_price_references": ordered_price_refs,
        "cash_scaling_factor": scaling.scaling_factor,
        "original_buy_intents": scaling.original_buy_intents,
        "scaled_buy_intents": scaling.scaled_buy_intents,
        "buy_rejections": scaling.rejected_buys,
        "attempted_scaled_quantities": scaling.attempted_scaled_quantities,
        "discarded_quantities": scaling.discarded_quantities,
        "execution_config": config,
    }
    if plan.same_timestamp_phase_ordered:
        payload["same_timestamp_phase_ordered"] = True
    execution_config_hash = sha256(canonical_json_bytes(config)).hexdigest()
    batch_id = sha256(canonical_json_bytes(payload)).hexdigest()
    batch = ExecutionBatch(
        batch_id,
        plan.account_id,
        plan.proposal_id,
        plan.decision_ts_ns.value,
        plan.eligible_execution_ts_ns.value,
        plan.dataset_revision_id,
        plan.sell_intents,
        eligible_sells,
        sell_rejections,
        scaling.original_buy_intents,
        scaling.scaled_buy_intents,
        scaling.rejected_buys,
        ordered_price_refs,
        post_sell_available_cash,
        scaling.scaling_factor,
        scaling.original_required_cash,
        scaling.required_cash,
        scaling.residual_cash,
        execution_config_hash,
        scaling.attempted_scaled_quantities,
        scaling.discarded_quantities,
        same_timestamp_phase_ordered=plan.same_timestamp_phase_ordered,
    )
    return batch, scaling
