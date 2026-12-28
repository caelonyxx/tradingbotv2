"""Stable public states returned by stateful numerical operators."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class OperatorStatus(StrEnum):
    EMPTY = "EMPTY"
    WARMING_UP = "WARMING_UP"
    VALID = "VALID"
    INVALID_INPUT = "INVALID_INPUT"
    NUMERICALLY_UNSTABLE = "NUMERICALLY_UNSTABLE"


class InvalidInputPolicy(StrEnum):
    REJECT = "REJECT"
    SKIP_INVALID = "SKIP_INVALID"
    RESET_ON_GAP = "RESET_ON_GAP"


@dataclass(frozen=True, slots=True)
class OperatorResult:
    value: float | tuple[float, float] | None
    status: OperatorStatus
    accepted_count: int
    window_size: int | None
    warmup_required: int
    timestamp_ns: int | None

    @property
    def is_valid(self) -> bool:
        return self.status is OperatorStatus.VALID

    @property
    def validity_mask(self) -> bool:
        """Scalar validity mask; false for warm-up, missing and unstable outputs."""
        return self.status is OperatorStatus.VALID
