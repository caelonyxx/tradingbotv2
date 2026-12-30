"""Cost-report and component reconciliation invariants."""

from __future__ import annotations

from decimal import Decimal, localcontext
from typing import TYPE_CHECKING

from momentum_research_lab.execution.costs.base import CostStatus

if TYPE_CHECKING:
    from momentum_research_lab.execution.costs.attribution import ExecutionCostReport


def _validate_optional_component(status: CostStatus, amount: Decimal | None) -> None:
    if status in (CostStatus.UNAVAILABLE, CostStatus.UNMODELED):
        if amount is not None:
            raise ValueError("unavailable or unmodeled component cannot have an amount")
    elif status in (CostStatus.ZERO, CostStatus.NOT_APPLICABLE):
        if amount != 0:
            raise ValueError("zero or not-applicable component must have zero amount")
    elif amount is None or not amount.is_finite() or amount < 0:
        raise ValueError("estimated cost component must have a finite nonnegative amount")


def validate_execution_cost_report(report: ExecutionCostReport) -> None:
    """Fail closed if cost statuses, arithmetic attribution or fee ownership disagree."""
    if report.fill_quantity.amount <= 0:
        raise ValueError("cost report requires a positive fill quantity")
    if report.commission_status not in (CostStatus.ZERO, CostStatus.ESTIMATED):
        raise ValueError("commission must be modeled for each executed fill")
    if not report.commission_amount.is_finite() or report.commission_amount < 0:
        raise ValueError("commission amount must be finite and nonnegative")
    if not report.commission_rate_bps.is_finite() or report.commission_rate_bps < 0:
        raise ValueError("commission rate must be finite and nonnegative")
    if report.commission_status is CostStatus.ZERO and (
        report.commission_amount != 0 or report.commission_rate_bps != 0
    ):
        raise ValueError("zero commission status must have zero amount and rate")
    if report.commission_status is CostStatus.ESTIMATED and report.commission_rate_bps <= 0:
        raise ValueError("estimated commission must have a positive rate")
    _validate_optional_component(report.spread_status, report.spread_cost)
    _validate_optional_component(report.impact_status, report.impact_cost)
    _validate_optional_component(report.slippage_status, report.slippage_cost)
    if report.slippage_status is CostStatus.ESTIMATED and (
        report.slippage_rate_bps is None
        or not report.slippage_rate_bps.is_finite()
        or report.slippage_rate_bps <= 0
    ):
        raise ValueError("estimated slippage requires a positive rate")
    if report.slippage_status is CostStatus.ZERO and report.slippage_rate_bps != 0:
        raise ValueError("zero slippage requires a zero rate")
    if (
        report.slippage_status
        in (
            CostStatus.UNAVAILABLE,
            CostStatus.UNMODELED,
            CostStatus.NOT_APPLICABLE,
        )
        and report.slippage_rate_bps is not None
    ):
        raise ValueError("unmodeled slippage cannot claim a rate")
    if not all(
        value.is_finite()
        for value in (
            report.market_movement_cost,
            report.execution_friction_cost,
            report.implementation_shortfall,
            report.total_attributed_cost,
        )
    ):
        raise ValueError("shortfall attribution values must be finite")
    # Check at the precision used to calculate, not the caller's ambient precision.
    with localcontext() as ctx:
        ctx.prec = 34
        if (
            report.implementation_shortfall
            != report.market_movement_cost + report.execution_friction_cost
        ):
            raise ValueError("implementation shortfall decomposition does not reconcile")
        if (
            report.total_attributed_cost
            != report.implementation_shortfall + report.commission_amount
        ):
            raise ValueError("total attributed cost must include commission exactly once")
    if report.opportunity_cost_status in (CostStatus.ZERO, CostStatus.NOT_APPLICABLE):
        if report.opportunity_cost != 0:
            raise ValueError("zero or not-applicable opportunity cost must be zero")
    elif report.opportunity_cost_status in (CostStatus.UNAVAILABLE, CostStatus.UNMODELED):
        if report.opportunity_cost is not None:
            raise ValueError("unavailable opportunity cost cannot have an amount")
    elif report.opportunity_cost is None or not report.opportunity_cost.is_finite():
        raise ValueError("estimated opportunity cost must be finite")
    if report.funding_status is not CostStatus.NOT_APPLICABLE or report.funding_cost != 0:
        raise ValueError("funding is not applicable to the initial spot account")
    if report.borrow_status is not CostStatus.NOT_APPLICABLE or report.borrow_cost != 0:
        raise ValueError("borrow is not applicable to the initial long-only spot account")
