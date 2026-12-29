"""Reusable float64 numerical parity comparator with explicit zero handling."""

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class NumericalTolerance:
    relative: float = 1e-12
    absolute: float = 1e-14
    denominator_floor: float = 1e-15

    def __post_init__(self) -> None:
        values = (self.relative, self.absolute, self.denominator_floor)
        if any(not math.isfinite(value) or value < 0 for value in values):
            raise ValueError("numerical tolerances must be finite and nonnegative")
        if self.denominator_floor == 0:
            raise ValueError("relative-error denominator floor must be positive")


@dataclass(frozen=True, slots=True)
class NumericalComparison:
    reference: float
    actual: float
    absolute_error: float | None
    relative_error: float | None
    allowed_error: float | None
    equivalent: bool


def compare_float64(
    reference: float, actual: float, tolerance: NumericalTolerance = NumericalTolerance()
) -> NumericalComparison:
    """Compare finite binary64 values; nonfinite values are never equivalent."""
    if not math.isfinite(reference) or not math.isfinite(actual):
        return NumericalComparison(reference, actual, None, None, None, False)
    absolute_error = abs(reference - actual)
    denominator = max(abs(reference), abs(actual), tolerance.denominator_floor)
    relative_error = absolute_error / denominator
    allowed_error = max(
        tolerance.absolute,
        tolerance.relative * max(abs(reference), abs(actual)),
    )
    return NumericalComparison(
        reference,
        actual,
        absolute_error,
        relative_error,
        allowed_error,
        absolute_error <= allowed_error,
    )
