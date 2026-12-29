"""Deterministic proportional scaling of buy intents at the execution boundary."""

from dataclasses import dataclass, replace
from decimal import Decimal, localcontext

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.orders import OrderIntent
from momentum_research_lab.domain.primitives import Money, Quantity
from momentum_research_lab.execution.config import ExecutionConfig
from momentum_research_lab.execution.errors import MissingExecutionPriceError
from momentum_research_lab.execution.costs.cost_models import (
    ExecutionCostEngine,
    ExecutionCostTerms,
)
from momentum_research_lab.execution.precision import (
    MarketOrderConstraints,
    round_down_to_step,
    validate_market_order,
)
from momentum_research_lab.execution.prices import ExecutionPrice
from momentum_research_lab.execution.rebalance import (
    PlanningRejection,
    PlanningRejectionCode,
)


@dataclass(frozen=True, slots=True)
class CashScalingResult:
    original_buy_intents: tuple[OrderIntent, ...]
    scaled_buy_intents: tuple[OrderIntent, ...]
    rejected_buys: tuple[PlanningRejection, ...]
    scaling_factor: Decimal
    available_cash: Money
    original_required_cash: Decimal
    required_cash: Decimal
    residual_cash: Decimal
    attempted_scaled_quantities: tuple[tuple[InstrumentId, Decimal], ...]
    discarded_quantities: tuple[tuple[InstrumentId, Decimal], ...]


def _rejection_code(reason: str) -> PlanningRejectionCode:
    lowered = reason.lower()
    if "insufficient cash" in lowered:
        return PlanningRejectionCode.INSUFFICIENT_CASH
    if "minimum quantity" in lowered:
        return PlanningRejectionCode.BELOW_MINIMUM_QUANTITY
    if "minimum notional" in lowered:
        return PlanningRejectionCode.BELOW_MINIMUM_NOTIONAL
    if "maximum quantity" in lowered:
        return PlanningRejectionCode.ABOVE_MAXIMUM_QUANTITY
    if "maximum notional" in lowered:
        return PlanningRejectionCode.ABOVE_MAXIMUM_NOTIONAL
    return PlanningRejectionCode.INVALID_QUANTITY_STEP


def scale_buy_intents(
    buy_intents: tuple[OrderIntent, ...],
    post_sell_available_cash: Money,
    execution_prices: dict[InstrumentId, ExecutionPrice],
    config: ExecutionConfig,
) -> CashScalingResult:
    """Scale buys after sells have been booked; this function does not mutate cash."""
    if post_sell_available_cash.amount < 0:
        raise ValueError("post-sale available cash must be nonnegative")
    if any(intent.side is not OrderSide.BUY for intent in buy_intents):
        raise ValueError("cash scaling accepts buy intents only")
    ordered = tuple(sorted(buy_intents, key=lambda item: str(item.instrument_id)))
    cost_engine = ExecutionCostEngine.from_execution_config(config)
    priced: list[tuple[OrderIntent, ExecutionCostTerms]] = []
    for intent in ordered:
        execution_price = execution_prices.get(intent.instrument_id)
        if execution_price is None:
            raise MissingExecutionPriceError(
                f"missing eligible open price for {intent.instrument_id}"
            )
        if intent.quantity_step is None:
            raise ValueError("buy intent lacks validated quantity step")
        terms = cost_engine.calculate_fill_terms(
            intent.requested_quantity,
            execution_price.price,
            OrderSide.BUY,
            post_sell_available_cash.currency,
        )
        priced.append((intent, terms))
    with localcontext() as ctx:
        ctx.prec = 34
        total_required = sum(
            (
                intent.requested_quantity.amount * terms.fill_price.amount
                + (terms.commission.amount or Decimal(0))
                for intent, terms in priced
            ),
            Decimal(0),
        )
        alpha = (
            Decimal(1)
            if total_required <= post_sell_available_cash.amount or total_required == 0
            else post_sell_available_cash.amount / total_required
        )
        scaled: list[OrderIntent] = []
        rejected: list[PlanningRejection] = []
        attempted: list[tuple[InstrumentId, Decimal]] = []
        discarded: list[tuple[InstrumentId, Decimal]] = []
        scaled_required = Decimal(0)
        for intent, original_terms in priced:
            if intent.quantity_step is None:
                raise ValueError("buy intent lacks validated quantity step")
            step = intent.quantity_step.amount
            original_quantity = intent.requested_quantity.amount
            scaled_quantity = round_down_to_step(original_quantity * alpha, step)
            attempted.append((intent.instrument_id, scaled_quantity))
            constraints = MarketOrderConstraints(
                step,
                None if intent.minimum_quantity is None else intent.minimum_quantity.amount,
                None if intent.maximum_quantity is None else intent.maximum_quantity.amount,
                intent.minimum_notional,
                intent.maximum_notional,
            )
            scaled_terms = (
                None
                if scaled_quantity == 0
                else cost_engine.calculate_fill_terms(
                    Quantity(scaled_quantity),
                    original_terms.reference_price,
                    OrderSide.BUY,
                    post_sell_available_cash.currency,
                )
            )
            reason = (
                "insufficient cash to support one valid quantity step"
                if scaled_terms is None
                else validate_market_order(
                    scaled_quantity,
                    scaled_terms.fill_price,
                    constraints,
                )
            )
            if reason is not None:
                discarded.append((intent.instrument_id, original_quantity))
                rejected.append(
                    PlanningRejection(
                        intent.instrument_id,
                        _rejection_code(reason),
                        reason,
                        intent.metadata_revision_id,
                    )
                )
                continue
            discarded.append((intent.instrument_id, original_quantity - scaled_quantity))
            assert scaled_terms is not None
            updated = replace(intent, requested_quantity=Quantity(scaled_quantity))
            scaled.append(updated)
            scaled_required += (
                scaled_quantity * scaled_terms.fill_price.amount
                + (scaled_terms.commission.amount or Decimal(0))
            )
        if scaled_required > post_sell_available_cash.amount:
            raise ValueError("proportional buy scaling exceeded available cash")
        return CashScalingResult(
            ordered,
            tuple(scaled),
            tuple(rejected),
            alpha,
            post_sell_available_cash,
            total_required,
            scaled_required,
            post_sell_available_cash.amount - scaled_required,
            tuple(attempted),
            tuple(discarded),
        )
