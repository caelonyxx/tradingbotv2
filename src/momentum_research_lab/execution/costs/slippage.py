"""Deterministic adverse slippage models."""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import Protocol

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.primitives import Price, Quantity
from momentum_research_lab.execution.costs.base import CostStatus, PriceAdjustmentResult


class SlippageModel(Protocol):
    @property
    def model_id(self) -> str: ...

    @property
    def model_version(self) -> str: ...

    def adjust(
        self, quantity: Quantity, reference_price: Price, side: OrderSide
    ) -> PriceAdjustmentResult: ...


@dataclass(frozen=True, slots=True)
class FixedAdverseSlippageModel:
    rate_bps: Decimal
    model_id: str = "FIXED_ADVERSE_SLIPPAGE_BPS"
    model_version: str = "1.0.0"

    def __post_init__(self) -> None:
        if not isinstance(self.rate_bps, Decimal):
            raise TypeError("slippage rate must use Decimal")
        if not self.rate_bps.is_finite() or self.rate_bps < 0:
            raise ValueError("slippage rate must be finite and nonnegative")
        if self.rate_bps >= Decimal("10000"):
            raise ValueError("slippage rate must be less than 10000 basis points")
        if not self.model_id.strip() or not self.model_version.strip():
            raise ValueError("slippage model identity must be nonempty")

    def adjust(
        self, quantity: Quantity, reference_price: Price, side: OrderSide
    ) -> PriceAdjustmentResult:
        if quantity.amount <= 0:
            raise ValueError("slippage requires positive executed quantity")
        with localcontext() as ctx:
            ctx.prec = 34
            rate = self.rate_bps / Decimal("10000")
            multiplier = Decimal(1) + rate if side is OrderSide.BUY else Decimal(1) - rate
            adjusted = reference_price.amount * multiplier
            # Same operation order as ExecutionCostEngine's reconciliation check, so long
            # inputs round identically.
            cost = quantity.amount * reference_price.amount * self.rate_bps / Decimal("10000")
        status = CostStatus.ZERO if self.rate_bps == 0 else CostStatus.ESTIMATED
        return PriceAdjustmentResult(
            status,
            reference_price.amount,
            adjusted,
            cost,
            self.rate_bps,
            self.model_id,
            self.model_version,
        )
