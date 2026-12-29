"""Immutable execution-cost report and optional opportunity-cost estimate."""

from dataclasses import dataclass
from decimal import Decimal, localcontext

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.identifiers import FillId, InstrumentId, OrderId
from momentum_research_lab.domain.primitives import Currency, Price, Quantity
from momentum_research_lab.execution.costs.base import CostStatus
from momentum_research_lab.execution.costs.cost_models import ExecutionCostTerms
from momentum_research_lab.execution.costs.implementation_shortfall import (
    calculate_implementation_shortfall,
)
from momentum_research_lab.execution.costs.validation import validate_execution_cost_report


@dataclass(frozen=True, slots=True)
class OpportunityCostEstimate:
    status: CostStatus
    amount: Decimal | None

    def __post_init__(self) -> None:
        if self.status in (CostStatus.ZERO, CostStatus.NOT_APPLICABLE):
            if self.amount != 0:
                raise ValueError("zero or not-applicable opportunity cost requires zero amount")
        elif self.status is CostStatus.UNAVAILABLE or self.status is CostStatus.UNMODELED:
            if self.amount is not None:
                raise ValueError("unavailable opportunity cost must not fabricate an amount")
        elif self.amount is None or not self.amount.is_finite():
            raise ValueError("estimated opportunity cost must be finite")


def calculate_opportunity_cost(
    unfilled_quantity: Quantity,
    side: OrderSide,
    decision_reference_price: Price,
    evaluation_price: Price | None,
) -> OpportunityCostEstimate:
    """Estimate the signed cost of unfilled quantity when a later benchmark is supplied."""
    if unfilled_quantity.amount < 0:
        raise ValueError("unfilled quantity must be nonnegative")
    if unfilled_quantity.amount == 0:
        return OpportunityCostEstimate(CostStatus.ZERO, Decimal(0))
    if evaluation_price is None:
        return OpportunityCostEstimate(CostStatus.UNAVAILABLE, None)
    direction = Decimal(1) if side is OrderSide.BUY else Decimal(-1)
    with localcontext() as ctx:
        ctx.prec = 34
        amount = unfilled_quantity.amount * direction * (
            evaluation_price.amount - decision_reference_price.amount
        )
    status = CostStatus.ZERO if amount == 0 else CostStatus.ESTIMATED
    return OpportunityCostEstimate(status, amount)


@dataclass(frozen=True, slots=True)
class ExecutionCostReport:
    order_id: OrderId
    fill_id: FillId
    instrument_id: InstrumentId
    side: OrderSide
    fill_quantity: Quantity
    currency: Currency
    decision_reference_price: Price
    execution_reference_price: Price
    fill_price: Price
    commission_status: CostStatus
    commission_amount: Decimal
    commission_rate_bps: Decimal
    spread_status: CostStatus
    spread_cost: Decimal | None
    slippage_status: CostStatus
    slippage_cost: Decimal | None
    slippage_rate_bps: Decimal | None
    impact_status: CostStatus
    impact_cost: Decimal | None
    market_movement_cost: Decimal
    execution_friction_cost: Decimal
    implementation_shortfall: Decimal
    total_attributed_cost: Decimal
    cost_model_id: str
    cost_model_version: str
    scenario_id: str
    scenario_configuration_hash: str
    opportunity_cost_status: CostStatus = CostStatus.UNAVAILABLE
    opportunity_cost: Decimal | None = None
    funding_status: CostStatus = CostStatus.NOT_APPLICABLE
    funding_cost: Decimal = Decimal(0)
    borrow_status: CostStatus = CostStatus.NOT_APPLICABLE
    borrow_cost: Decimal = Decimal(0)

    def __post_init__(self) -> None:
        if self.fill_quantity.amount <= 0:
            raise ValueError("execution cost report requires positive fill quantity")
        if not self.cost_model_id.strip() or not self.cost_model_version.strip():
            raise ValueError("execution cost report model identity must be nonempty")
        if not self.scenario_id.strip():
            raise ValueError("execution cost report scenario identity must be nonempty")
        if (
            len(self.scenario_configuration_hash) != 64
            or any(char not in "0123456789abcdef" for char in self.scenario_configuration_hash)
        ):
            raise ValueError("scenario configuration hash must be lowercase SHA-256")


def build_execution_cost_report(
    *,
    order_id: OrderId,
    fill_id: FillId,
    instrument_id: InstrumentId,
    side: OrderSide,
    fill_quantity: Quantity,
    decision_reference_price: Price,
    terms: ExecutionCostTerms,
    opportunity_cost: OpportunityCostEstimate | None = None,
) -> ExecutionCostReport:
    if terms.commission.amount is None or terms.commission.rate_bps is None:
        raise ValueError("executed fill requires a modeled commission amount and rate")
    shortfall = calculate_implementation_shortfall(
        fill_quantity,
        side,
        decision_reference_price,
        terms.reference_price,
        terms.fill_price,
        terms.commission.amount,
    )
    opportunity = opportunity_cost or OpportunityCostEstimate(CostStatus.UNAVAILABLE, None)
    report = ExecutionCostReport(
        order_id=order_id,
        fill_id=fill_id,
        instrument_id=instrument_id,
        side=side,
        fill_quantity=fill_quantity,
        currency=terms.commission.currency,
        decision_reference_price=decision_reference_price,
        execution_reference_price=terms.reference_price,
        fill_price=terms.fill_price,
        commission_status=terms.commission.status,
        commission_amount=terms.commission.amount,
        commission_rate_bps=terms.commission.rate_bps,
        spread_status=terms.spread.status,
        spread_cost=terms.spread.amount,
        slippage_status=terms.slippage.status,
        slippage_cost=terms.slippage.amount,
        slippage_rate_bps=terms.slippage.rate_bps,
        impact_status=terms.market_impact.status,
        impact_cost=terms.market_impact.amount,
        market_movement_cost=shortfall.market_movement_cost,
        execution_friction_cost=shortfall.execution_friction_cost,
        implementation_shortfall=shortfall.price_shortfall,
        total_attributed_cost=shortfall.total_shortfall,
        cost_model_id=terms.model_id,
        cost_model_version=terms.model_version,
        scenario_id=terms.scenario_id,
        scenario_configuration_hash=terms.scenario_configuration_hash,
        opportunity_cost_status=opportunity.status,
        opportunity_cost=opportunity.amount,
    )
    validate_execution_cost_report(report)
    return report
