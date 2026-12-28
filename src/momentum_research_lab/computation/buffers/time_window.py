"""Reserved time-duration window semantics; count windows remain the Stage 4 baseline."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TimeDurationWindowSpec:
    """Half-open timestamp interval contract for a future time-window implementation."""

    duration_ns: int
    start_inclusive: bool = True
    end_inclusive: bool = False

    def __post_init__(self) -> None:
        if (
            isinstance(self.duration_ns, bool)
            or not isinstance(self.duration_ns, int)
            or self.duration_ns <= 0
        ):
            raise ValueError("duration_ns must be a positive integer")
        if not isinstance(self.start_inclusive, bool) or not isinstance(
            self.end_inclusive, bool
        ):
            raise ValueError("time-window boundary flags must be booleans")
