"""Immutable execution cost attribution reports."""

from dataclasses import dataclass
from decimal import Decimal

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.identifiers import FillId, InstrumentId, OrderId
from momentum_research_lab.domain.primitives import Currency, Price, Quantity
from momentum_research_lab.execution.costs.base import CostStatus
from momentum_research_lab.execution.costs.cost_models import ExecutionCostTerms
from momentum_research_lab.execution.costs.implementation_shortfall import (
    calculate_implementation_shortfall,
)
from momentum_research_lab.execution.costs.opportunity_cost import OpportunityCostResult


@dataclass(frozen=True, slots=True)
class ExecutionCostReport:
    order_id: OrderId
    fill_id: FillId
    instrument_id: InstrumentId
    side: OrderSide
    fill_quantity: Quantity
    decision_reference_price: Price
    execution_reference_price: Price
    fill_price: Price
    commission_amount: Decimal
    commission_currency: Currency
    commission_rate_bps: Decimal
    commission_status: CostStatus
    spread_status: CostStatus
    spread_cost: Decimal | None
    slippage_rate_bps: Decimal | None
    slippage_cost: Decimal | None
    impact_status: CostStatus
    impact_cost: Decimal | None
    market_movement_cost: Decimal
    execution_friction_cost: Decimal
    implementation_shortfall: Decimal
    total_attributed_cost: Decimal
    cost_model_id: str
    cost_model_version: str
    opportunity_cost_status: CostStatus = CostStatus.NOT_APPLICABLE
    opportunity_cost_amount: Decimal | None = Decimal(0)
    funding_status: CostStatus = CostStatus.NOT_APPLICABLE
    funding_cost: Decimal | None = Decimal(0)
    borrow_status: CostStatus = CostStatus.NOT_APPLICABLE
    borrow_cost: Decimal | None = Decimal(0)

    def __post_init__(self) -> None:
        if self.fill_quantity.amount <= 0:
            raise ValueError("execution cost report requires positive fill quantity")
        if self.commission_amount < 0 or not self.commission_amount.is_finite():
            raise ValueError("commission amount must be finite and nonnegative")
        if not self.cost_model_id.strip() or not self.cost_model_version.strip():
            raise ValueError("cost model identity must be nonempty")
        if self.total_attributed_cost != self.implementation_shortfall + self.commission_amount:
            raise ValueError("total attributed cost must equal price shortfall plus commission")
        for status, amount in (
            (self.opportunity_cost_status, self.opportunity_cost_amount),
            (self.funding_status, self.funding_cost),
            (self.borrow_status, self.borrow_cost),
        ):
            if status in (CostStatus.ZERO, CostStatus.NOT_APPLICABLE) and amount != 0:
                raise ValueError("zero or not-applicable cost must have zero amount")
            if status in (CostStatus.UNAVAILABLE, CostStatus.UNMODELED) and amount is not None:
                raise ValueError("unavailable or unmodeled cost must have None amount")
            if status is CostStatus.ESTIMATED and (
                amount is None or not amount.is_finite()
            ):
                raise ValueError("estimated cost must have a finite amount")


def build_execution_cost_report(
    *,
    order_id: OrderId,
    fill_id: FillId,
    instrument_id: InstrumentId,
    side: OrderSide,
    fill_quantity: Quantity,
    decision_reference_price: Price,
    execution_reference_price: Price,
    terms: ExecutionCostTerms,
    opportunity_cost: OpportunityCostResult | None = None,
) -> ExecutionCostReport:
    if terms.reference_price != execution_reference_price:
        raise ValueError("cost terms use a different execution reference price")
    if (
        terms.commission.status not in (CostStatus.ZERO, CostStatus.ESTIMATED)
        or terms.commission.amount is None
        or terms.commission.rate_bps is None
    ):
        raise ValueError("commission must be explicitly modeled for an executed fill")
    shortfall = calculate_implementation_shortfall(
        fill_quantity,
        side,
        decision_reference_price,
        execution_reference_price,
        terms.fill_price,
        terms.commission.amount or Decimal(0),
    )
    commission_rate = terms.commission.rate_bps or Decimal(0)
    return ExecutionCostReport(
        order_id,
        fill_id,
        instrument_id,
        side,
        fill_quantity,
        decision_reference_price,
        execution_reference_price,
        terms.fill_price,
        terms.commission.amount or Decimal(0),
        terms.commission.currency,
        commission_rate,
        terms.commission.status,
        terms.spread.status,
        terms.spread.amount,
        terms.slippage.rate_bps,
        terms.slippage.amount,
        terms.market_impact.status,
        terms.market_impact.amount,
        shortfall.market_movement,
        shortfall.execution_friction,
        shortfall.price_shortfall,
        shortfall.total_with_commission,
        terms.model_id,
        terms.model_version,
        (
            CostStatus.NOT_APPLICABLE
            if opportunity_cost is None
            else opportunity_cost.status
        ),
        Decimal(0) if opportunity_cost is None else opportunity_cost.amount,
    )
