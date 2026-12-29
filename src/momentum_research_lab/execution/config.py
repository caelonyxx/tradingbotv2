"""Immutable assumptions for deterministic order planning."""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class ExecutionConfig:
    execution_model_id: str = "NEXT_OPEN_ASSUMED_FULL_FILL"
    commission_bps: Decimal = Decimal("10")
    slippage_bps: Decimal = Decimal("5")

    def __post_init__(self) -> None:
        if not self.execution_model_id.strip():
            raise ValueError("execution model ID must be nonempty")
        for name in ("commission_bps", "slippage_bps"):
            value = getattr(self, name)
            if not isinstance(value, Decimal):
                raise TypeError(f"{name} must use Decimal")
            if not value.is_finite() or value < 0:
                raise ValueError(f"{name} must be finite and nonnegative")
        if self.slippage_bps >= Decimal("10000"):
            raise ValueError("slippage must be less than 10000 basis points")
