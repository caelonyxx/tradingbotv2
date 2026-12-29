"""Spread model interface and explicit no-quote baseline."""

from dataclasses import dataclass
from typing import Protocol

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.primitives import Price, Quantity
from momentum_research_lab.execution.costs.base import CostStatus, PriceAdjustmentResult


class SpreadModel(Protocol):
    @property
    def model_id(self) -> str: ...

    @property
    def model_version(self) -> str: ...

    def adjust(
        self, quantity: Quantity, reference_price: Price, side: OrderSide
    ) -> PriceAdjustmentResult: ...


@dataclass(frozen=True, slots=True)
class UnavailableSpreadModel(SpreadModel):
    model_id: str = "SPREAD_UNAVAILABLE_NO_BID_ASK"
    model_version: str = "1.0.0"

    def adjust(
        self, quantity: Quantity, reference_price: Price, side: OrderSide
    ) -> PriceAdjustmentResult:
        del quantity, side
        return PriceAdjustmentResult(
            CostStatus.UNAVAILABLE,
            reference_price.amount,
            reference_price.amount,
            None,
            None,
            self.model_id,
            self.model_version,
        )
