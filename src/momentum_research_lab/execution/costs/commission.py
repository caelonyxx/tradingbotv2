"""Per-fill commission models."""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import Protocol

from momentum_research_lab.domain.primitives import Currency, Price, Quantity
from momentum_research_lab.execution.costs.base import CostComponent, CostStatus


class CommissionModel(Protocol):
    @property
    def model_id(self) -> str: ...

    @property
    def model_version(self) -> str: ...

    def calculate(self, quantity: Quantity, price: Price, currency: Currency) -> CostComponent: ...


@dataclass(frozen=True, slots=True)
class BpsCommissionModel(CommissionModel):
    rate_bps: Decimal
    model_id: str = "PER_SIDE_BPS_COMMISSION"
    model_version: str = "1.0.0"

    def __post_init__(self) -> None:
        if not isinstance(self.rate_bps, Decimal):
            raise TypeError("commission rate must use Decimal")
        if not self.rate_bps.is_finite() or self.rate_bps < 0:
            raise ValueError("commission rate must be finite and nonnegative")
        if not self.model_id.strip() or not self.model_version.strip():
            raise ValueError("commission model identity must be nonempty")

    def calculate(self, quantity: Quantity, price: Price, currency: Currency) -> CostComponent:
        if quantity.amount <= 0:
            raise ValueError("commission is calculated only for positive executed quantity")
        with localcontext() as ctx:
            ctx.prec = 34
            notional = abs(quantity.amount * price.amount)
            fee = notional * self.rate_bps / Decimal("10000")
        status = CostStatus.ZERO if self.rate_bps == 0 else CostStatus.ESTIMATED
        return CostComponent(
            status, fee, currency, self.rate_bps, self.model_id, self.model_version
        )
