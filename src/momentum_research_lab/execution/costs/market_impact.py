"""Market-impact interface and explicit unmodeled baseline."""

from dataclasses import dataclass
from typing import Protocol

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.primitives import Price, Quantity
from momentum_research_lab.execution.costs.base import CostStatus, PriceAdjustmentResult


class MarketImpactModel(Protocol):
    @property
    def model_id(self) -> str: ...

    @property
    def model_version(self) -> str: ...

    def adjust(
        self, quantity: Quantity, reference_price: Price, side: OrderSide
    ) -> PriceAdjustmentResult: ...


@dataclass(frozen=True, slots=True)
class NoMarketImpactAssumption(MarketImpactModel):
    model_id: str = "NO_MARKET_IMPACT_ASSUMPTION"
    model_version: str = "1.0.0"

    def adjust(
        self, quantity: Quantity, reference_price: Price, side: OrderSide
    ) -> PriceAdjustmentResult:
        del quantity, side
        return PriceAdjustmentResult(
            CostStatus.UNMODELED,
            reference_price.amount,
            reference_price.amount,
            None,
            None,
            self.model_id,
            self.model_version,
        )
