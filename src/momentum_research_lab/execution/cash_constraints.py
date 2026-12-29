"""Deterministic proportional scaling of buy intents at the execution boundary."""

from dataclasses import dataclass, replace
from decimal import Decimal, localcontext

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.orders import OrderIntent
from momentum_research_lab.domain.primitives import Money, Price, Quantity
from momentum_research_lab.execution.config import ExecutionConfig
from momentum_research_lab.execution.errors import MissingExecutionPriceError
from momentum_research_lab.execution.precision import round_down_to_step, validate_market_order
from momentum_research_lab.execution.rebalance import PlanningRejection, PlanningRejectionCode


@dataclass(frozen=True, slots=True)
class CashScalingResult:
    original_buy_intents: tuple[OrderIntent, ...]
    scaled_buy_intents: tuple[OrderIntent, ...]
    rejected_buys: tuple[PlanningRejection, ...]
    scaling_factor: Decimal
    available_cash: Money
    required_cash: Decimal
    residual_cash: Decimal
    discarded_quantities: tuple[tuple[InstrumentId, Decimal], ...]


def _fill_price(reference: Price, config: ExecutionConfig, side: OrderSide) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 34
        rate = config.slippage_bps / Decimal("10000")
        multiplier = Decimal(1) + rate if side is OrderSide.BUY else Decimal(1) - rate
        return reference.amount * multiplier


def _required_cash(intent: OrderIntent, price: Decimal, config: ExecutionConfig) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 34
        notional = intent.requested_quantity.amount * price
        fee = notional * config.commission_bps / Decimal("10000")
        return notional + fee


def scale_buy_intents(
    buy_intents: tuple[OrderIntent, ...],
    post_sell_available_cash: Money,
    execution_prices: dict[InstrumentId, Price],
    config: ExecutionConfig,
) -> CashScalingResult:
    """Scale buys after sells have been booked; this function does not mutate cash."""
    if post_sell_available_cash.amount < 0:
        raise ValueError("post-sale available cash must be nonnegative")
    if any(intent.side is not OrderSide.BUY for intent in buy_intents):
        raise ValueError("cash scaling accepts buy intents only")
    ordered = tuple(sorted(buy_intents, key=lambda item: str(item.instrument_id)))
    priced: list[tuple[OrderIntent, Decimal]] = []
    rejected: list[PlanningRejection] = []
    for intent in ordered:
        reference = execution_prices.get(intent.instrument_id)
        if reference is None:
            raise MissingExecutionPriceError(
                f"missing eligible open price for {intent.instrument_id}"
            )
        if intent.quantity_step is None:
            raise ValueError("buy intent lacks validated quantity step")
        fill_price = _fill_price(reference, config, OrderSide.BUY)
        priced.append((intent, fill_price))
    with localcontext() as ctx:
        ctx.prec = 34
        total_required = sum(
            (_required_cash(intent, price, config) for intent, price in priced),
            Decimal(0),
        )
        alpha = (
            Decimal(1)
            if total_required <= post_sell_available_cash.amount or total_required == 0
            else post_sell_available_cash.amount / total_required
        )
        scaled: list[OrderIntent] = []
        discarded: list[tuple[InstrumentId, Decimal]] = []
        scaled_required = Decimal(0)
        for intent, price in priced:
            step = intent.quantity_step.amount  # type: ignore[union-attr]
            original_quantity = intent.requested_quantity.amount
            scaled_quantity = round_down_to_step(original_quantity * alpha, step)
            discarded.append((intent.instrument_id, original_quantity - scaled_quantity))
            constraints_error = validate_market_order(
                scaled_quantity,
                Price(price),
                # Minimum/maximum constraints are validated at planning time. The
                # final fill boundary rechecks notional using the actual open.
                __import__(
                    "momentum_research_lab.execution.precision",
                    fromlist=["MarketOrderConstraints"],
                ).MarketOrderConstraints(step, None, None, None, None),
            ) if scaled_quantity > 0 else "scaled quantity is zero"
            if constraints_error is not None:
                rejected.append(
                    PlanningRejection(
                        intent.instrument_id,
                        PlanningRejectionCode.BELOW_MINIMUM_QUANTITY,
                        constraints_error,
                        intent.metadata_revision_id,
                    )
                )
                continue
            updated = replace(intent, requested_quantity=Quantity(scaled_quantity))
            scaled.append(updated)
            scaled_required += _required_cash(updated, price, config)
        if scaled_required > post_sell_available_cash.amount:
            raise ValueError("proportional buy scaling exceeded available cash")
        return CashScalingResult(
            ordered,
            tuple(scaled),
            tuple(rejected),
            alpha,
            post_sell_available_cash,
            scaled_required,
            post_sell_available_cash.amount - scaled_required,
            tuple(discarded),
        )
