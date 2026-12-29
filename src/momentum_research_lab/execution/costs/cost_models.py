"""Compose decomposed price adjustments and per-fill commission exactly once."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, localcontext

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.primitives import Currency, Price, Quantity
from momentum_research_lab.execution.config import ExecutionConfig
from momentum_research_lab.execution.costs.base import CostComponent, CostRateAssumption, CostStatus
from momentum_research_lab.execution.costs.commission import BpsCommissionModel, CommissionModel
from momentum_research_lab.execution.costs.market_impact import (
    MarketImpactModel,
    NoMarketImpactAssumption,
)
from momentum_research_lab.execution.costs.slippage import FixedAdverseSlippageModel, SlippageModel
from momentum_research_lab.execution.costs.spread import SpreadModel, UnavailableSpreadModel


@dataclass(frozen=True, slots=True)
class ExecutionCostTerms:
    reference_price: Price
    fill_price: Price
    spread: CostComponent
    slippage: CostComponent
    market_impact: CostComponent
    commission: CostComponent
    total_adverse_rate_bps: Decimal
    model_id: str
    model_version: str


class ExecutionCostEngine:
    """Deterministic composition of enabled price costs and separate commission."""

    def __init__(
        self,
        commission_model: CommissionModel,
        slippage_model: SlippageModel,
        spread_model: SpreadModel,
        market_impact_model: MarketImpactModel,
        *,
        model_id: str = "DECOMPOSED_EXECUTION_COSTS",
        model_version: str = "1.0.0",
    ) -> None:
        self.commission_model = commission_model
        self.slippage_model = slippage_model
        self.spread_model = spread_model
        self.market_impact_model = market_impact_model
        self.model_id = model_id
        self.model_version = model_version
        if not model_id.strip() or not model_version.strip():
            raise ValueError("composite cost model identity must be nonempty")

    @classmethod
    def from_execution_config(cls, config: ExecutionConfig) -> ExecutionCostEngine:
        return cls(
            BpsCommissionModel(config.commission_bps),
            FixedAdverseSlippageModel(config.slippage_bps),
            UnavailableSpreadModel(),
            NoMarketImpactAssumption(),
        )

    @staticmethod
    def _component(
        assumption: CostRateAssumption,
        quantity: Quantity,
        reference_price: Price,
        currency: Currency,
    ) -> CostComponent:
        if assumption.status in (CostStatus.UNAVAILABLE, CostStatus.UNMODELED):
            amount = None
        elif assumption.status is CostStatus.NOT_APPLICABLE:
            amount = Decimal(0)
        else:
            assert assumption.rate_bps is not None
            with localcontext() as ctx:
                ctx.prec = 34
                amount = (
                    quantity.amount
                    * reference_price.amount
                    * assumption.rate_bps
                    / Decimal("10000")
                )
        return CostComponent(
            assumption.status,
            amount,
            currency,
            assumption.rate_bps,
            assumption.model_id,
            assumption.model_version,
        )

    def calculate_fill_terms(
        self,
        quantity: Quantity,
        reference_price: Price,
        side: OrderSide,
        currency: Currency,
    ) -> ExecutionCostTerms:
        if quantity.amount <= 0:
            raise ValueError("cost calculation requires positive executed quantity")
        spread_result = self.spread_model.adjust(quantity, reference_price, side)
        slippage_result = self.slippage_model.adjust(quantity, reference_price, side)
        impact_result = self.market_impact_model.adjust(quantity, reference_price, side)
        assumptions = (spread_result, slippage_result, impact_result)
        sign = Decimal(1) if side is OrderSide.BUY else Decimal(-1)
        for result in assumptions:
            if result.reference_price_amount != reference_price.amount:
                raise ValueError("cost model returned a mismatched reference price")
            if result.status in (CostStatus.ZERO, CostStatus.ESTIMATED):
                assert result.rate_bps is not None
                with localcontext() as ctx:
                    ctx.prec = 34
                    expected_price = reference_price.amount * (
                        Decimal(1) + sign * result.rate_bps / Decimal("10000")
                    )
                    expected_cost = (
                        quantity.amount
                        * reference_price.amount
                        * result.rate_bps
                        / Decimal("10000")
                    )
                if (
                    result.adjusted_price_amount != expected_price
                    or result.cost_amount != expected_cost
                ):
                    raise ValueError("cost model price and amount do not reconcile to its rate")
        rates = [
            item.rate_bps
            for item in assumptions
            if item.status in (CostStatus.ZERO, CostStatus.ESTIMATED)
        ]
        if any(rate is None for rate in rates):
            raise ValueError("modeled cost assumption is missing its rate")
        with localcontext() as ctx:
            ctx.prec = 34
            total_rate = sum((rate for rate in rates if rate is not None), Decimal(0))
            fill_amount = reference_price.amount * (
                Decimal(1) + sign * total_rate / Decimal("10000")
            )
        fill_price = Price(fill_amount)
        spread = self._component(
            CostRateAssumption(
                spread_result.status,
                spread_result.rate_bps,
                spread_result.model_id,
                spread_result.model_version,
            ),
            quantity,
            reference_price,
            currency,
        )
        slippage = self._component(
            CostRateAssumption(
                slippage_result.status,
                slippage_result.rate_bps,
                slippage_result.model_id,
                slippage_result.model_version,
            ),
            quantity,
            reference_price,
            currency,
        )
        impact = self._component(
            CostRateAssumption(
                impact_result.status,
                impact_result.rate_bps,
                impact_result.model_id,
                impact_result.model_version,
            ),
            quantity,
            reference_price,
            currency,
        )
        commission = self.commission_model.calculate(quantity, fill_price, currency)
        return ExecutionCostTerms(
            reference_price,
            fill_price,
            spread,
            slippage,
            impact,
            commission,
            total_rate,
            self.model_id,
            self.model_version,
        )
