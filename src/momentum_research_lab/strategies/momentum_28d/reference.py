"""Independent Decimal reference for the Stage 1 28-day momentum contract."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from momentum_research_lab.features.validity import FeatureValidityStatus

REQUIRED_CLOSES = 29


@dataclass(frozen=True, slots=True)
class Momentum28ReferenceResult:
    validity_status: FeatureValidityStatus
    momentum: Decimal | None
    exact_sign: int | None
    input_count: int
    warmup_required: int = REQUIRED_CLOSES
    warmup_observed: int = 0

    def __post_init__(self) -> None:
        if self.input_count < 0 or self.warmup_observed < 0:
            raise ValueError("reference input and warm-up counts must be nonnegative")
        if self.validity_status is FeatureValidityStatus.VALID:
            if self.momentum is None or self.exact_sign not in (-1, 0, 1):
                raise ValueError("valid momentum reference requires value and exact sign")
            if not self.momentum.is_finite():
                raise ValueError("valid momentum reference must be finite")
        elif self.momentum is not None or self.exact_sign is not None:
            raise ValueError("invalid reference result must not contain a substitute signal")


def calculate_momentum_28d_reference(
    closes: Sequence[Decimal | None],
) -> Momentum28ReferenceResult:
    """Calculate the final 28-interval return directly from Decimal source closes.

    The caller must supply a contiguous sequence in observation order. The
    function deliberately uses no feature registry or Stage 4 rolling operator.
    """
    if len(closes) < REQUIRED_CLOSES:
        return Momentum28ReferenceResult(
            FeatureValidityStatus.WARMING_UP,
            None,
            None,
            len(closes),
            warmup_observed=len(closes),
        )

    window = closes[-REQUIRED_CLOSES:]
    if any(value is None for value in window):
        return Momentum28ReferenceResult(
            FeatureValidityStatus.MISSING_OBSERVATION,
            None,
            None,
            len(window),
            warmup_observed=0,
        )

    typed_closes = tuple(value for value in window if value is not None)
    if any(not value.is_finite() or value <= 0 for value in typed_closes):
        return Momentum28ReferenceResult(
            FeatureValidityStatus.INVALID_INPUT,
            None,
            None,
            len(typed_closes),
            warmup_observed=0,
        )

    prior = typed_closes[0]
    current = typed_closes[-1]
    momentum = current / prior - Decimal(1)
    exact_sign = 1 if current > prior else -1 if current < prior else 0
    return Momentum28ReferenceResult(
        FeatureValidityStatus.VALID,
        momentum,
        exact_sign,
        REQUIRED_CLOSES,
        warmup_observed=REQUIRED_CLOSES,
    )
